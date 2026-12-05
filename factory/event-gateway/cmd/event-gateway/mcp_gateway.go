// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json/v2"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/coder/websocket"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/tbhb-dev/tbhbdev/factory/event-gateway/internal/filter"
)

const (
	gatewayURLEnv        = "EVENT_GATEWAY_URL"
	gatewayTokenEnv      = "EVENT_GATEWAY_TOKEN"
	gatewayTokenFileEnv  = "EVENT_GATEWAY_TOKEN_FILE"
	gatewayRetryMin      = time.Second
	gatewayRetryMax      = 30 * time.Second
	gatewayRetryFactor   = 2
	gatewayDeliveryLimit = 1000
	gatewayNoURL         = "EVENT_GATEWAY_URL is not set."
	gatewayNoToken       = "Neither EVENT_GATEWAY_TOKEN nor EVENT_GATEWAY_TOKEN_FILE is set."
	gatewayUnreadable    = "EVENT_GATEWAY_TOKEN_FILE cannot be read or is empty."
	gatewayRotateReason  = "Waiting for a replacement token in EVENT_GATEWAY_TOKEN_FILE."
	gatewayRetryReason   = "Gateway token was rejected. Retrying with EVENT_GATEWAY_TOKEN_FILE."
)

var (
	errGatewayToken        = errors.New("gateway token rejected")
	errGatewayUnauthorized = errors.New("gateway handshake unauthorized")
	errGatewayHello        = errors.New("invalid gateway hello subscription")
	errGatewayRedial       = errors.New("gateway subscriptions changed")
)

// gatewayCredentials holds the token variable, which wins, and the token file path.
type gatewayCredentials struct {
	token, file string
}

type gatewayRejection struct {
	token   string
	revoked bool
}

// read returns the token, or the reason there is none. The reason never carries the token.
func (c gatewayCredentials) read() (string, string) {
	if c.token != "" {
		return c.token, ""
	}

	if c.file == "" {
		return "", gatewayNoToken
	}

	data, err := os.ReadFile(c.file)
	token := strings.TrimSpace(string(data))

	if err != nil || token == "" {
		return "", gatewayUnreadable
	}

	return token, ""
}

func startMCPGateway(
	ctx context.Context, subscriptions *mcpSubscriptions, notifier *notifyingTransport, logger *slog.Logger,
) (*mcpGateway, func(context.Context, *mcp.InitializedRequest), func()) {
	endpoint := os.Getenv(gatewayURLEnv)
	credentials := gatewayCredentials{token: os.Getenv(gatewayTokenEnv), file: os.Getenv(gatewayTokenFileEnv)}
	_, missing := credentials.read()

	if endpoint == "" {
		missing = gatewayNoURL
	}

	gateway := new(mcpGateway)
	gateway.notConfigured, gateway.reason = missing != "", missing
	closeLog := func() {}

	if path := gatewayLogPath(); path != "" {
		closeLog = gateway.openLog(path)
	}

	ctx, cancel := context.WithCancel(ctx)

	var worker sync.WaitGroup

	return gateway, func(_ context.Context, req *mcp.InitializedRequest) {
			worker.Go(func() {
				notify := func(event channelEvent) bool {
					deliveryErr := notifier.deliverChannel(ctx, req.Session, event)
					logErr := notifier.logNotice(ctx, event)
					logger.DebugContext(ctx, "gateway notification",
						"delivered", deliveryErr == nil, "logged", logErr == nil)

					return deliveryErr == nil
				}
				if subscriptions.restored > 0 {
					notify(gatewayRestored(subscriptions.restored).channelEvent())
				}

				if missing != "" {
					notify(channelNotice{
						Level: channelWarning,
						Text:  "Gateway is not configured. " + missing,
					}.channelEvent())

					return
				}

				err := runMCPGateway(
					ctx,
					logger,
					endpoint,
					credentials,
					subscriptions,
					gateway,
					notify,
					waitGatewayRetry,
				)
				logger.DebugContext(ctx, "gateway client stopped", "failed", err != nil)
			})
		}, func() {
			cancel()
			worker.Wait()
			closeLog()
		}
}

// runMCPGateway forwards events and reconnects with capped backoff, using
// the current subscriptions and cursor on each connection.
func runMCPGateway(
	ctx context.Context,
	logger *slog.Logger,
	endpoint string,
	credentials gatewayCredentials,
	subscriptions *mcpSubscriptions,
	gateway *mcpGateway,
	notify func(channelEvent) bool,
	wait func(context.Context, time.Duration) bool,
) error {
	warnInsecureGateway(ctx, logger, endpoint)

	options := new(websocket.DialOptions)
	options.Subprotocols = []string{sessionProtocol}
	//nolint:exhaustruct_v5 // Keep the default transport and reject redirects.
	options.HTTPClient = &http.Client{
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}

	delay := gatewayRetryMin

	var deliveries gatewayDeliveries

	deliveries.ids = make(map[string]struct{}, gatewayDeliveryLimit)
	receive := func(kind websocket.MessageType, data []byte) {
		if lostAt, at, reconnected := gateway.onReady(); reconnected {
			notify(gatewayReconnected(lostAt, at).channelEvent())
		}

		if kind == websocket.MessageText {
			forwardGatewayFrame(sessionJSON[sessionObject](data), subscriptions, &deliveries, gateway, notify)
		}
	}

	var rejection gatewayRejection

	for ctx.Err() == nil {
		previous := rejection

		var err error

		rejection, err = connectGateway(ctx, logger, endpoint, credentials, rejection, options,
			subscriptions, gateway, receive)

		select {
		case <-ctx.Done():
			return nil
		default:
		}

		rejected := errors.Is(err, errGatewayToken) || errors.Is(err, errGatewayUnauthorized)

		switch {
		case rejected && credentials.token != "":
			rejectGatewayToken(gateway, notify, delay, true)

			return errGatewayToken
		case rejected:
			delay = rejectGatewayToken(gateway, notify, delay, rejection != previous)
		case errors.Is(err, errGatewayRedial):
			continue
		case err != nil:
			return err
		}

		if lostAt, wasConnected := gateway.onDisconnected(); wasConnected {
			notify(gatewayConnectionLost(lostAt).channelEvent())

			delay = gatewayRetryMin
		}

		logger.DebugContext(ctx, "gateway retry scheduled", "delay_seconds", int(delay/time.Second))

		if !wait(ctx, delay) {
			break
		}

		delay = min(gatewayRetryFactor*delay, gatewayRetryMax)
	}

	return nil
}

// connectGateway rereads the token and skips a token explicitly revoked by the server.
func connectGateway(
	ctx context.Context,
	logger *slog.Logger,
	endpoint string,
	credentials gatewayCredentials,
	rejection gatewayRejection,
	options *websocket.DialOptions,
	subscriptions *mcpSubscriptions,
	gateway *mcpGateway,
	receive func(websocket.MessageType, []byte),
) (gatewayRejection, error) {
	token, missing := credentials.read()
	switch {
	case missing != "":
		gateway.setReason(missing)

		return rejection, nil
	case token == rejection.token && rejection.revoked:
		gateway.setReason(gatewayRotateReason)

		return rejection, nil
	case rejection.revoked:
		gateway.setReason("")
	}

	options.HTTPHeader = http.Header{"Authorization": {"Bearer " + token}}
	err := runGatewayConnection(ctx, logger, endpoint, options, subscriptions, receive)

	switch {
	case errors.Is(err, errGatewayUnauthorized):
		if credentials.token == "" {
			gateway.setReason(gatewayRetryReason)
		}

		return gatewayRejection{token: token, revoked: false}, err
	case errors.Is(err, errGatewayToken):
		return gatewayRejection{token: token, revoked: true}, err
	default:
		return gatewayRejection{}, err
	}
}

func warnInsecureGateway(ctx context.Context, logger *slog.Logger, endpoint string) {
	parsed, err := url.Parse(endpoint)
	if err != nil {
		return
	}

	switch parsed.Scheme {
	case httpScheme, "ws":
		host := parsed.Hostname()
		if !loopbackHost(host) && !net.ParseIP(host).IsPrivate() {
			logger.WarnContext(ctx, "Gateway connection uses an unencrypted WebSocket.")
		}
	}
}

func waitGatewayRetry(ctx context.Context, delay time.Duration) bool {
	timer := time.NewTimer(delay)
	defer timer.Stop()

	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}

// runGatewayConnection returns an error only when retrying cannot help.
func runGatewayConnection(
	ctx context.Context,
	logger *slog.Logger,
	endpoint string,
	options *websocket.DialOptions,
	subscriptions *mcpSubscriptions,
	receive func(websocket.MessageType, []byte),
) error {
	conn, response, err := websocket.Dial(ctx, endpoint, options)
	if err != nil {
		// The dial error may contain the URL, headers or an untrusted reply.
		if response != nil {
			defer response.Body.Close()

			if response.StatusCode == http.StatusUnauthorized {
				return errGatewayUnauthorized
			}
		}

		return nil
	}

	defer func() {
		logger.DebugContext(ctx, "gateway socket cleanup", "closed", conn.CloseNow() == nil)
	}()

	// The server may expand each payload byte to a JSON escape.
	conn.SetReadLimit(int64(len(`\u003c`)*maxPayload + sessionFrameLimit))

	connCtx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)

	subs, cursor, unwatch := subscriptions.watch(func() { cancel(errGatewayRedial) })
	defer unwatch()

	frames, err := gatewayHelloFrames(subs, cursor, subscriptions.imported)
	if err != nil {
		return err
	}

	for err == nil {
		if len(frames) > 0 {
			err = conn.Write(connCtx, websocket.MessageText, frames[0])
			frames = frames[1:]

			continue
		}

		kind, data, readErr := conn.Read(connCtx)
		if readErr == nil {
			receive(kind, data)
		}

		err = readErr
	}

	switch {
	case websocket.CloseStatus(err) == tokenRevoked:
		return errGatewayToken
	case errors.Is(context.Cause(connCtx), errGatewayRedial):
		return errGatewayRedial
	default:
		return nil
	}
}

func rejectGatewayToken(
	gateway *mcpGateway, notify func(channelEvent) bool, delay time.Duration, warn bool,
) time.Duration {
	_, wasConnected := gateway.onDisconnected()

	if warn {
		notify((channelNotice{Level: channelWarning, Text: "Gateway token was rejected."}).channelEvent())
	}

	if wasConnected {
		return gatewayRetryMin
	}

	return delay
}

func gatewayHelloFrames(subscriptions []filter.Subscription, cursor *uint64, imported bool) ([][]byte, error) {
	const (
		prefix = `{"type":"hello","subscriptions":[`
		final  = `]}`
		more   = `],"more":true}`
	)

	var frames [][]byte

	frame := []byte(prefix)

	switch {
	case cursor != nil:
		frame = strconv.AppendUint([]byte(`{"type":"hello","resume_after":`), *cursor, decimal)
		frame = append(frame, `,"subscriptions":[`...)
	case imported:
		frame = []byte(`{"type":"hello","import":true,"subscriptions":[`)
	}

	for index, sub := range subscriptions {
		suffix := final
		if index+1 < len(subscriptions) {
			suffix = more
		}

		// Encode without HTML escapes so a valid label list fits in one frame.
		item, err := json.Marshal(sub)
		if err != nil || len(prefix)+len(item)+len(suffix) > sessionFrameLimit {
			return nil, errGatewayHello
		}

		if len(frame)+len(item)+len(suffix) > sessionFrameLimit {
			frames = append(frames, append(bytes.TrimSuffix(frame, []byte(",")), more...))
			frame = []byte(prefix)
		}

		frame = append(append(frame, item...), ',')
	}

	return append(frames, append(bytes.TrimSuffix(frame, []byte(",")), final...)), nil
}

type gatewayDeliveries struct {
	ids   map[string]struct{}
	order [gatewayDeliveryLimit]string
	next  int
}

func (d *gatewayDeliveries) remember(id string) {
	delete(d.ids, d.order[d.next])
	d.ids[id] = struct{}{}
	d.order[d.next] = id
	d.next = (d.next + 1) % len(d.order)
}

func forwardGatewayFrame(
	frame sessionObject,
	subscriptions *mcpSubscriptions,
	deliveries *gatewayDeliveries,
	gateway *mcpGateway,
	notify func(channelEvent) bool,
) {
	switch sessionJSON[string](frame[typeKey]) {
	case channelEventKey:
		event := channelEvent{
			provider:   sessionJSON[string](frame[channelProviderKey]),
			event:      sessionJSON[string](frame[channelEventKey]),
			delivery:   sessionJSON[string](frame["delivery"]),
			repository: sessionJSON[*string](frame[channelRepositoryKey]),
			payload:    frame["payload"],
		}
		// Delivery IDs are scoped to their provider, as in the event store.
		deliveryID := event.provider + ":" + event.delivery
		if _, seen := deliveries.ids[deliveryID]; seen {
			gateway.record(gatewayDuplicate, event.delivery)
		} else {
			if !notify(event) {
				gateway.record(gatewayFailed, event.delivery)

				return
			}

			gateway.record(gatewayDelivered, event.delivery)

			if event.delivery != "" {
				deliveries.remember(deliveryID)
			}
		}
	case "caught_up", helloKind:
	case "gap":
		notify(gatewayGap(sessionJSON[uint64](frame["from"]), sessionJSON[uint64](frame["to"])).channelEvent())

		return
	default:
		return
	}

	seq, err := strconv.ParseUint(string(frame[seqKey]), decimal, 64)
	if err == nil {
		subscriptions.advanceCursor(seq)
	}
}
