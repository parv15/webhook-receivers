package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"regexp"
	"strings"
	"time"

	sentdm "github.com/sentdm/sent-dm-go"
	"github.com/sentdm/sent-dm-go/option"

	"github.com/sentdm-examples/webhook-receivers/gin/internal/config"
)

const (
	testEventType = "message.delivered"
	secretName    = "SENT_DM_WEBHOOK_SECRET"
)

var secretLine = regexp.MustCompile(`^\s*(export\s+)?` + secretName + `\s*=`)

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, strings.Join(strings.Fields(err.Error()), " "))
		os.Exit(1)
	}
}

func run(args []string) error {
	if len(args) == 0 || (args[0] != "register" && args[0] != "test") {
		return fmt.Errorf("Usage: go run ./cmd/cli register <https address> [--events a,b] or go run ./cmd/cli test.")
	}
	if err := config.LoadDotEnv(".env"); err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	if args[0] == "test" {
		client, err := newClient()
		if err != nil {
			return err
		}
		return testDelivery(ctx, client)
	}
	return register(ctx, args[1:])
}

func newClient() (sentdm.Client, error) {
	apiKey := os.Getenv("SENT_DM_API_KEY")
	if apiKey == "" {
		return sentdm.Client{}, fmt.Errorf("SENT_DM_API_KEY is not set. Add it to .env first.")
	}
	return sentdm.NewClient(option.WithAPIKey(apiKey)), nil
}

func describe(err error) error {
	var apiErr *sentdm.Error
	if !errors.As(err, &apiErr) {
		return fmt.Errorf("Could not reach the Sent API.")
	}
	if apiErr.StatusCode == 401 || apiErr.StatusCode == 403 {
		return fmt.Errorf("Sent rejected the API key. Check SENT_DM_API_KEY.")
	}
	var body struct {
		Error struct {
			Message string `json:"message"`
		} `json:"error"`
	}
	if json.Unmarshal([]byte(apiErr.RawJSON()), &body) == nil && body.Error.Message != "" {
		return fmt.Errorf("Sent returned an error (status %d): %s", apiErr.StatusCode, body.Error.Message)
	}
	return fmt.Errorf("Sent returned an error (status %d).", apiErr.StatusCode)
}

func register(ctx context.Context, args []string) error {
	flags := flag.NewFlagSet("register", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	events := flags.String("events", "message,contact,templates,channel", "comma separated event types")
	if err := flags.Parse(args); err != nil {
		return err
	}
	rest := flags.Args()
	if len(rest) == 0 || !strings.HasPrefix(rest[0], "https://") {
		return fmt.Errorf("The address must start with https://.")
	}
	if err := flags.Parse(rest[1:]); err != nil {
		return err
	}
	url := strings.TrimRight(rest[0], "/") + "/webhooks/sent"

	var types []string
	for _, name := range strings.Split(*events, ",") {
		if name = strings.TrimSpace(name); name != "" {
			types = append(types, name)
		}
	}
	if len(types) == 0 {
		return fmt.Errorf("--events needs at least one event type.")
	}
	client, err := newClient()
	if err != nil {
		return err
	}
	created, err := client.Webhooks.New(ctx, sentdm.WebhookNewParams{
		DisplayName: sentdm.String("Webhook receiver"),
		EndpointURL: sentdm.String(url),
		EventTypes:  types,
	})
	if err != nil {
		return describe(err)
	}
	if created.Data.SigningSecret == "" {
		return fmt.Errorf("Sent did not return a signing secret.")
	}
	if err := saveSecret(".env", created.Data.SigningSecret); err != nil {
		return fmt.Errorf("The webhook was created at %s, but .env could not be written: %w. Rotate its signing secret in the Sent dashboard and set %s yourself.", url, err, secretName)
	}
	fmt.Printf("Webhook registered: %s\n", url)
	fmt.Printf("The signing secret was saved to .env as %s.\n", secretName)
	return nil
}

func testDelivery(ctx context.Context, client sentdm.Client) error {
	var latest *sentdm.WebhookResponse
	pager := client.Webhooks.ListAutoPaging(ctx, sentdm.WebhookListParams{})
	for pager.Next() {
		hook := pager.Current()
		if hook.ID != "" && (latest == nil || hook.CreatedAt.After(latest.CreatedAt)) {
			latest = &hook
		}
	}
	if err := pager.Err(); err != nil {
		return describe(err)
	}
	if latest == nil {
		return fmt.Errorf("No webhook is registered yet. Run the register command first.")
	}
	result, err := client.Webhooks.Test(ctx, latest.ID, sentdm.WebhookTestParams{EventType: sentdm.String(testEventType)})
	if err != nil {
		return describe(err)
	}
	if !result.JSON.Data.Valid() {
		return fmt.Errorf("Sent did not return a test result.")
	}
	if !result.Data.Success {
		return fmt.Errorf("The test delivery to %s failed. %s", latest.EndpointURL, result.Data.Message)
	}
	fmt.Printf("Test delivery sent to %s. %s\n", latest.EndpointURL, result.Data.Message)
	return nil
}

func saveSecret(path, secret string) error {
	var lines []string
	if data, err := os.ReadFile(path); err == nil {
		if text := strings.TrimRight(string(data), "\n"); text != "" {
			lines = strings.Split(text, "\n")
		}
	} else if !os.IsNotExist(err) {
		return err
	}
	replaced := false
	for i, line := range lines {
		if secretLine.MatchString(line) {
			lines[i] = secretName + "=" + secret
			replaced = true
		}
	}
	if !replaced {
		lines = append(lines, secretName+"="+secret)
	}
	if err := os.WriteFile(path, []byte(strings.Join(lines, "\n")+"\n"), 0o600); err != nil {
		return err
	}
	return os.Chmod(path, 0o600)
}
