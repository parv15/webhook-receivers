package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"strings"
	"time"

	sentdm "github.com/sentdm/sent-dm-go"
	"github.com/sentdm/sent-dm-go/option"

	"github.com/parv15/webhook-receivers/gin/internal/config"
)

const testEventType = "message.delivered"

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, strings.Join(strings.Fields(err.Error()), " "))
		os.Exit(1)
	}
}

func run(args []string) error {
	if len(args) == 0 || (args[0] != "register" && args[0] != "test") {
		return fmt.Errorf("Usage: go run ./cmd/cli register <https address> [--events a,b] or go run ./cmd/cli test")
	}
	if err := config.LoadDotEnv(".env"); err != nil {
		return err
	}
	apiKey := os.Getenv("SENT_DM_API_KEY")
	if apiKey == "" {
		return fmt.Errorf("SENT_DM_API_KEY is not set. Add it to .env first.")
	}
	client := sentdm.NewClient(option.WithAPIKey(apiKey))
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	if args[0] == "test" {
		return testDelivery(ctx, client)
	}
	return register(ctx, client, args[1:])
}

func register(ctx context.Context, client sentdm.Client, args []string) error {
	flags := flag.NewFlagSet("register", flag.ContinueOnError)
	events := flags.String("events", "message,contact,templates,channel", "comma separated event types")
	if err := flags.Parse(args); err != nil {
		return err
	}
	rest := flags.Args()
	if len(rest) == 0 {
		return fmt.Errorf("Pass the public https address of this receiver, for example https://example.com.")
	}
	if err := flags.Parse(rest[1:]); err != nil {
		return err
	}
	address := rest[0]
	if !strings.HasPrefix(address, "https://") {
		return fmt.Errorf("The address must start with https://.")
	}
	url := strings.TrimRight(address, "/") + "/webhooks/sent"

	var types []string
	for _, name := range strings.Split(*events, ",") {
		if name = strings.TrimSpace(name); name != "" {
			types = append(types, name)
		}
	}
	created, err := client.Webhooks.New(ctx, sentdm.WebhookNewParams{
		DisplayName: sentdm.String("Webhook receiver"),
		EndpointURL: sentdm.String(url),
		EventTypes:  types,
	})
	if err != nil {
		return fmt.Errorf("Sent could not create the webhook: %w", err)
	}
	if created.Data.SigningSecret == "" {
		return fmt.Errorf("Sent created the webhook but returned no signing secret.")
	}
	if err := saveSecret(".env", created.Data.SigningSecret); err != nil {
		return err
	}
	fmt.Printf("Webhook registered: %s\n", url)
	fmt.Println("The signing secret was saved to .env as SENT_DM_WEBHOOK_SECRET.")
	return nil
}

func testDelivery(ctx context.Context, client sentdm.Client) error {
	var latest *sentdm.WebhookResponse
	pager := client.Webhooks.ListAutoPaging(ctx, sentdm.WebhookListParams{})
	for pager.Next() {
		hook := pager.Current()
		if latest == nil || hook.CreatedAt.After(latest.CreatedAt) {
			latest = &hook
		}
	}
	if err := pager.Err(); err != nil {
		return fmt.Errorf("Sent could not list webhooks: %w", err)
	}
	if latest == nil {
		return fmt.Errorf("No webhook is registered yet. Run the register command first.")
	}
	result, err := client.Webhooks.Test(ctx, latest.ID, sentdm.WebhookTestParams{EventType: sentdm.String(testEventType)})
	if err != nil {
		return fmt.Errorf("Sent could not send the test delivery: %w", err)
	}
	if !result.Data.Success {
		return fmt.Errorf("The test delivery to %s failed: %s", latest.EndpointURL, result.Data.Message)
	}
	fmt.Printf("Test delivery sent to %s: %s\n", latest.EndpointURL, result.Data.Message)
	return nil
}

func saveSecret(path, secret string) error {
	const key = "SENT_DM_WEBHOOK_SECRET"
	var lines []string
	if data, err := os.ReadFile(path); err == nil {
		lines = strings.Split(strings.TrimRight(string(data), "\n"), "\n")
	} else if !os.IsNotExist(err) {
		return err
	}
	replaced := false
	for i, line := range lines {
		if strings.HasPrefix(strings.TrimSpace(line), key+"=") {
			lines[i] = key + "=" + secret
			replaced = true
		}
	}
	if !replaced {
		lines = append(lines, key+"="+secret)
	}
	return os.WriteFile(path, []byte(strings.Join(lines, "\n")+"\n"), 0o600)
}
