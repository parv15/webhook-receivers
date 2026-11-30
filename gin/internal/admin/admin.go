package admin

import (
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"
	"github.com/parv15/webhook-receivers/gin/internal/handlers"
)

type API struct {
	DB    *sql.DB
	Token string
}

func (a *API) Register(group *gin.RouterGroup) {
	group.Use(a.authorize)
	group.GET("/events", a.events)
	group.GET("/messages", a.messages)
	group.GET("/messages/:id", a.message)
	group.GET("/replies", a.replies)
	group.GET("/opt-outs", a.optOuts)
	group.GET("/stats", a.stats)
}

func (a *API) authorize(c *gin.Context) {
	if a.Token == "" {
		handlers.Fail(c, http.StatusForbidden, "admin_disabled", "The admin API is disabled because ADMIN_TOKEN is not set.")
		return
	}
	got := sha256.Sum256([]byte(strings.TrimPrefix(c.GetHeader("Authorization"), "Bearer ")))
	want := sha256.Sum256([]byte(a.Token))
	if !strings.HasPrefix(c.GetHeader("Authorization"), "Bearer ") || subtle.ConstantTimeCompare(got[:], want[:]) != 1 {
		handlers.Fail(c, http.StatusUnauthorized, "unauthorized", "A valid bearer token is required.")
	}
}

func invalidQuery(c *gin.Context) {
	handlers.Fail(c, http.StatusBadRequest, "invalid_query", "The query string is not valid.")
}

func internalError(c *gin.Context, err error) {
	_ = c.Error(err)
	handlers.Fail(c, http.StatusInternalServerError, "internal_error", "The request could not be completed.")
}

func limitOf(c *gin.Context) (int, bool) {
	raw, present := c.GetQuery("limit")
	if !present {
		return 50, true
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < 1 || n > 200 {
		invalidQuery(c)
		return 0, false
	}
	return n, true
}

type event struct {
	Seq              int64           `json:"seq"`
	ID               string          `json:"id"`
	Field            string          `json:"field"`
	Event            *string         `json:"event"`
	MessageID        *string         `json:"messageId"`
	Timestamp        string          `json:"timestamp"`
	ReceivedAt       string          `json:"receivedAt"`
	SignatureVersion int             `json:"signatureVersion"`
	Payload          json.RawMessage `json:"payload"`
}

const eventColumns = "seq, id, field, event, message_id, event_timestamp, received_at, signature_version, body"

func scanEvents(rows *sql.Rows) ([]event, error) {
	defer rows.Close()
	events := []event{}
	for rows.Next() {
		var e event
		var body string
		if err := rows.Scan(&e.Seq, &e.ID, &e.Field, &e.Event, &e.MessageID, &e.Timestamp, &e.ReceivedAt, &e.SignatureVersion, &body); err != nil {
			return nil, err
		}
		e.Payload = payloadOf(body)
		events = append(events, e)
	}
	return events, rows.Err()
}

func payloadOf(body string) json.RawMessage {
	var doc struct {
		Payload json.RawMessage `json:"payload"`
	}
	if json.Unmarshal([]byte(body), &doc) == nil && len(doc.Payload) > 0 && doc.Payload[0] == '{' {
		return doc.Payload
	}
	return json.RawMessage("{}")
}

func (a *API) events(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	query := "SELECT " + eventColumns + " FROM events WHERE 1 = 1"
	args := []any{}
	if raw, present := c.GetQuery("before"); present {
		before, err := strconv.ParseInt(raw, 10, 64)
		if err != nil {
			invalidQuery(c)
			return
		}
		query += " AND seq < ?"
		args = append(args, before)
	}
	if field := c.Query("field"); field != "" {
		query += " AND field = ?"
		args = append(args, field)
	}
	if id := c.Query("messageId"); id != "" {
		query += " AND message_id = ?"
		args = append(args, id)
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), query+" ORDER BY seq DESC LIMIT ?", append(args, limit)...)
	if err != nil {
		internalError(c, err)
		return
	}
	events, err := scanEvents(rows)
	if err != nil {
		internalError(c, err)
		return
	}
	var next any
	if len(events) == limit {
		next = events[len(events)-1].Seq
	}
	c.JSON(http.StatusOK, gin.H{"events": events, "nextBefore": next})
}

type message struct {
	MessageID    string  `json:"messageId"`
	Status       string  `json:"status"`
	Channel      *string `json:"channel"`
	TemplateName *string `json:"templateName"`
	ReasonCode   *string `json:"reasonCode"`
	Reason       *string `json:"reason"`
	ScheduledAt  *string `json:"scheduledAt"`
	LastEventAt  string  `json:"lastEventAt"`
	UpdatedAt    string  `json:"updatedAt"`
}

const messageColumns = "message_id, status, channel, template_name, reason_code, reason, scheduled_at, last_event_at, updated_at"

func (m *message) targets() []any {
	return []any{&m.MessageID, &m.Status, &m.Channel, &m.TemplateName, &m.ReasonCode, &m.Reason, &m.ScheduledAt, &m.LastEventAt, &m.UpdatedAt}
}

func (a *API) messages(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT "+messageColumns+" FROM messages ORDER BY updated_at DESC, message_id LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	messages := []message{}
	for rows.Next() {
		var m message
		if err := rows.Scan(m.targets()...); err != nil {
			internalError(c, err)
			return
		}
		messages = append(messages, m)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"messages": messages})
}

func (a *API) message(c *gin.Context) {
	id := c.Param("id")
	var m message
	err := a.DB.QueryRowContext(c.Request.Context(), "SELECT "+messageColumns+" FROM messages WHERE message_id = ?", id).Scan(m.targets()...)
	if errors.Is(err, sql.ErrNoRows) {
		handlers.Fail(c, http.StatusNotFound, "not_found", "No message with that id.")
		return
	}
	if err != nil {
		internalError(c, err)
		return
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT "+eventColumns+" FROM events WHERE message_id = ? ORDER BY seq ASC", id)
	if err != nil {
		internalError(c, err)
		return
	}
	events, err := scanEvents(rows)
	if err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"message": m, "events": events})
}

func (a *API) replies(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	type reply struct {
		MessageID         string  `json:"messageId"`
		From              string  `json:"from"`
		To                *string `json:"to"`
		Text              *string `json:"text"`
		Channel           *string `json:"channel"`
		ComplianceKeyword bool    `json:"complianceKeyword"`
		ReceivedAt        string  `json:"receivedAt"`
	}
	rows, err := a.DB.QueryContext(c.Request.Context(),
		"SELECT message_id, from_number, to_number, text, channel, compliance_keyword, received_at FROM replies ORDER BY received_at DESC, message_id LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	replies := []reply{}
	for rows.Next() {
		var r reply
		if err := rows.Scan(&r.MessageID, &r.From, &r.To, &r.Text, &r.Channel, &r.ComplianceKeyword, &r.ReceivedAt); err != nil {
			internalError(c, err)
			return
		}
		replies = append(replies, r)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"replies": replies})
}

func (a *API) optOuts(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	type optOut struct {
		Phone    string  `json:"phone"`
		OptedOut bool    `json:"optedOut"`
		Source   *string `json:"source"`
		EventAt  string  `json:"eventAt"`
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT phone, opted_out, source, event_at FROM opt_outs ORDER BY event_at DESC, phone LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	optOuts := []optOut{}
	for rows.Next() {
		var o optOut
		if err := rows.Scan(&o.Phone, &o.OptedOut, &o.Source, &o.EventAt); err != nil {
			internalError(c, err)
			return
		}
		optOuts = append(optOuts, o)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"optOuts": optOuts})
}

func (a *API) stats(c *gin.Context) {
	ctx := c.Request.Context()
	counts := map[string]int{}
	for key, table := range map[string]string{"events": "events", "messages": "messages", "replies": "replies", "optOuts": "opt_outs"} {
		var n int
		if err := a.DB.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+table).Scan(&n); err != nil {
			internalError(c, err)
			return
		}
		counts[key] = n
	}
	rows, err := a.DB.QueryContext(ctx, "SELECT field, COUNT(*) FROM events GROUP BY field")
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	byField := map[string]int{}
	for rows.Next() {
		var field string
		var n int
		if err := rows.Scan(&field, &n); err != nil {
			internalError(c, err)
			return
		}
		byField[field] = n
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{
		"events": counts["events"], "messages": counts["messages"], "replies": counts["replies"],
		"optOuts": counts["optOuts"], "byField": byField,
	})
}
