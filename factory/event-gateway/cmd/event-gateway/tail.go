// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

var (
	errTailUsage = errors.New(
		"usage: event-gateway events tail [-url URL] [-provider P] [-event E] [-from SEQ] [-interval D]",
	)
	errTailURL   = errors.New("set EVENT_GATEWAY_URL or -url to a valid HTTP or HTTPS URL")
	errTailToken = errors.New("set EVENT_GATEWAY_TOKEN to a gateway read token")
)

var (
	errTailUnavailable = errors.New("gateway read API unavailable")
	errTailRequest     = errors.New("gateway read request failed")
)

type eventTail struct {
	endpoint *url.URL
	token    string
	interval time.Duration
}

func runEvents(ctx context.Context, out io.Writer, handler slog.Handler, args []string) error {
	if len(args) == 0 || args[0] != "tail" {
		return errTailUsage
	}

	flags := flag.NewFlagSet("events tail", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	address := flags.String("url", os.Getenv(gatewayURLEnv), "gateway URL")
	provider := flags.String(channelProviderKey, "", "provider filter")
	event := flags.String(channelEventKey, "", "event filter")
	interval := flags.Duration("interval", time.Second, "poll interval")

	var after uint64

	starting := true

	flags.Func("from", "read events after this sequence", func(value string) error {
		sequence, err := strconv.ParseUint(value, decimal, 64)
		if err != nil {
			return errTailUsage
		}

		after, starting = sequence, false

		return nil
	})

	if flags.Parse(args[1:]) != nil || flags.NArg() != 0 || *interval <= 0 {
		return errTailUsage
	}

	endpoint, err := url.Parse(*address)
	if err != nil || endpoint.Hostname() == "" || (endpoint.Scheme != httpScheme && endpoint.Scheme != "https") {
		return errTailURL
	}

	token := os.Getenv(gatewayTokenEnv)
	if token == "" {
		return errTailToken
	}

	endpoint.Path = "/" + strings.TrimPrefix(endpoint.Path, "/")
	endpoint = endpoint.JoinPath(eventsPath)
	query := endpoint.Query()

	for key, value := range map[string]string{channelProviderKey: *provider, channelEventKey: *event} {
		if value == "" {
			query.Del(key)
		} else {
			query.Set(key, value)
		}
	}

	endpoint.RawQuery = query.Encode()
	tail := eventTail{endpoint: endpoint, token: token, interval: *interval}

	return tail.follow(ctx, out, slog.New(handler), after, starting)
}

func (tail eventTail) follow(
	ctx context.Context,
	out io.Writer,
	logger *slog.Logger,
	after uint64,
	starting bool,
) error {
	outage := false
	encoder := json.NewEncoder(out)

	for {
		page, err := tail.poll(ctx, after, starting)
		switch {
		case errors.Is(err, errTailUnavailable):
			if !outage && ctx.Err() == nil {
				logger.WarnContext(ctx, err.Error())
			}

			outage = true
		case err != nil:
			return err
		default:
			outage = false

			writeErr := page.writeTail(ctx, logger, encoder, starting)
			if writeErr != nil {
				return writeErr
			}

			after = page.LastSeq

			if len(page.Events) == pageLimit {
				continue
			}

			starting = false
		}

		select {
		case <-ctx.Done():
			return nil
		case <-time.After(tail.interval):
		}
	}
}

func (page *eventPage) writeTail(ctx context.Context, logger *slog.Logger, encoder *json.Encoder, starting bool) error {
	if page.Gap != nil {
		logger.WarnContext(ctx, fmt.Sprintf("missing events %d to %d", page.Gap["from"], page.Gap["to"]))
	}

	if starting {
		return nil
	}

	for _, event := range page.Events {
		err := encoder.Encode(event)
		if err != nil {
			return fmt.Errorf("write event: %w", err)
		}
	}

	return nil
}

func (tail eventTail) poll(ctx context.Context, after uint64, starting bool) (eventPage, error) {
	endpoint := *tail.endpoint
	query := endpoint.Query()
	query.Set("after", strconv.FormatUint(after, decimal))

	if starting {
		// Only the unfiltered feed can establish the stream's current end.
		query.Del(channelProviderKey)
		query.Del(channelEventKey)
	}

	endpoint.RawQuery = query.Encode()

	ctx, cancel := context.WithTimeout(ctx, writeTimeout)
	defer cancel()

	var (
		page    eventPage
		request http.Request
	)

	request.Method = http.MethodGet
	request.URL = &endpoint
	request.Header = http.Header{"Authorization": {"Bearer " + tail.token}}

	response, err := http.DefaultTransport.RoundTrip(request.WithContext(ctx))
	if err != nil {
		return page, errTailUnavailable
	}

	defer func() { _ = response.Body.Close() }()

	switch {
	case response.StatusCode == http.StatusUnauthorized || response.StatusCode == http.StatusForbidden:
		return page, errGatewayToken
	case response.StatusCode >= http.StatusInternalServerError:
		return page, fmt.Errorf("%w (HTTP %d)", errTailUnavailable, response.StatusCode)
	case response.StatusCode != http.StatusOK:
		return page, fmt.Errorf("%w (HTTP %d)", errTailRequest, response.StatusCode)
	}

	decodeErr := json.NewDecoder(response.Body).Decode(&page)
	if decodeErr != nil {
		return page, errTailUnavailable
	}

	return page, nil
}
