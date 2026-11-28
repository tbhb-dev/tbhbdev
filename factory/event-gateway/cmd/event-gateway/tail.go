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
	"time"
)

var (
	errTailUsage = errors.New(
		"usage: event-gateway events tail [-url URL] [-provider P] [-event E] [-from SEQ] [-interval D]",
	)
	errTailURL         = errors.New("set EVENT_GATEWAY_URL or -url to a valid HTTP or HTTPS URL")
	errTailToken       = errors.New("set EVENT_GATEWAY_TOKEN to a gateway read token")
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
	provider := flags.String("provider", "", "provider filter")
	event := flags.String("event", "", "event filter")
	interval := flags.Duration("interval", time.Second, "poll interval")
	var cursor *uint64
	flags.Func("from", "read events after this sequence", func(value string) error {
		sequence, err := strconv.ParseUint(value, decimal, 64)
		if err != nil {
			return errTailUsage
		}

		cursor = &sequence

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

	endpoint = endpoint.JoinPath(eventsPath)
	query := endpoint.Query()
	for key, value := range map[string]string{"provider": *provider, "event": *event} {
		query.Del(key)
		if value != "" {
			query.Set(key, value)
		}
	}

	endpoint.RawQuery = query.Encode()
	tail := eventTail{endpoint: endpoint, token: token, interval: *interval}

	return tail.follow(ctx, out, slog.New(handler), cursor)
}

func (tail eventTail) follow(ctx context.Context, out io.Writer, logger *slog.Logger, from *uint64) error {
	var after uint64
	starting, outage := from == nil, false
	if from != nil {
		after = *from
	}

	encoder := json.NewEncoder(out)
	for {
		page, err := tail.poll(ctx, after, starting)
		if ctx.Err() != nil {
			return nil
		}

		switch {
		case errors.Is(err, errTailUnavailable):
			if !outage {
				logger.WarnContext(ctx, err.Error())
			}

			outage = true
		case err != nil:
			return err
		default:
			outage = false
			if page.Gap != nil {
				logger.WarnContext(ctx, fmt.Sprintf("missing events %d to %d", page.Gap["from"], page.Gap["to"]))
			}

			if !starting {
				for _, event := range page.Events {
					if encodeErr := encoder.Encode(event); encodeErr != nil {
						return fmt.Errorf("write event: %w", encodeErr)
					}
				}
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

func (tail eventTail) poll(ctx context.Context, after uint64, starting bool) (eventPage, error) {
	endpoint := *tail.endpoint
	query := endpoint.Query()
	query.Set("after", strconv.FormatUint(after, decimal))
	if starting {
		// Only the unfiltered feed can establish the stream's current end.
		query.Del("provider")
		query.Del("event")
	}

	endpoint.RawQuery = query.Encode()
	ctx, cancel := context.WithTimeout(ctx, writeTimeout)
	defer cancel()

	var page eventPage
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint.String(), nil)
	if err != nil {
		return page, errTailURL
	}

	request.Header.Set("Authorization", "Bearer "+tail.token)
	response, err := http.DefaultTransport.RoundTrip(request)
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

	if json.NewDecoder(response.Body).Decode(&page) != nil {
		return page, errTailUnavailable
	}

	return page, nil
}
