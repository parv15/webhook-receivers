package config

import (
	"bufio"
	"errors"
	"fmt"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
)

type Config struct {
	WebhookSecret string
	APIKey        string
	AdminToken    string
	DatabasePath  string
	RetentionDays int
	Port          string

	AlertURL       string
	AlertAttempts  int
	AlertBackoffMS int
	AlertTimeoutMS int
}

func Load() (Config, error) {
	if err := LoadDotEnv(".env"); err != nil {
		return Config{}, err
	}
	days, err := wholeNumber("RETENTION_DAYS", 30, 0, 36500)
	if err != nil {
		return Config{}, err
	}
	port, err := wholeNumber("PORT", 8080, 1, 65535)
	if err != nil {
		return Config{}, err
	}
	alertURL, err := alertWebhookURL()
	if err != nil {
		return Config{}, err
	}
	attempts, err := wholeNumber("ALERT_RETRY_ATTEMPTS", 5, 1, 20)
	if err != nil {
		return Config{}, err
	}
	backoff, err := wholeNumber("ALERT_BACKOFF_MS", 5000, 0, 3600000)
	if err != nil {
		return Config{}, err
	}
	timeout, err := wholeNumber("ALERT_TIMEOUT_MS", 10000, 100, 60000)
	if err != nil {
		return Config{}, err
	}
	return Config{
		WebhookSecret: os.Getenv("SENT_DM_WEBHOOK_SECRET"),
		APIKey:        os.Getenv("SENT_DM_API_KEY"),
		AdminToken:    os.Getenv("ADMIN_TOKEN"),
		DatabasePath:  orDefault(os.Getenv("DATABASE_PATH"), "./data/events.db"),
		RetentionDays: days,
		Port:          strconv.Itoa(port),

		AlertURL:       alertURL,
		AlertAttempts:  attempts,
		AlertBackoffMS: backoff,
		AlertTimeoutMS: timeout,
	}, nil
}

func orDefault(value, fallback string) string {
	if value == "" {
		return fallback
	}
	return value
}

var digits = regexp.MustCompile(`^[0-9]{1,9}$`)

func wholeNumber(name string, fallback, low, high int) (int, error) {
	text := strings.TrimSpace(os.Getenv(name))
	if text == "" {
		return fallback, nil
	}
	if n, _ := strconv.Atoi(text); digits.MatchString(text) && n >= low && n <= high {
		return n, nil
	}
	return 0, fmt.Errorf("%s must be a whole number from %d to %d.", name, low, high)
}

// alertWebhookURL returns the trimmed address, or "" when alerts are off.
// The error text never contains the address itself.
func alertWebhookURL() (string, error) {
	text := strings.TrimSpace(os.Getenv("ALERT_WEBHOOK_URL"))
	if text == "" {
		return "", nil
	}
	bad := errors.New("ALERT_WEBHOOK_URL must be an https:// address, or an http:// address on localhost.")
	u, err := url.Parse(text)
	if err != nil || u.Hostname() == "" {
		return "", bad
	}
	switch u.Scheme {
	case "https":
	case "http":
		if host := strings.ToLower(u.Hostname()); host != "localhost" && host != "127.0.0.1" && host != "::1" {
			return "", bad
		}
	default:
		return "", bad
	}
	return text, nil
}

func LoadDotEnv(path string) error {
	file, err := os.Open(path)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		key, value, ok := parseLine(scanner.Text())
		if !ok {
			continue
		}
		if _, present := os.LookupEnv(key); !present {
			if err := os.Setenv(key, value); err != nil {
				return err
			}
		}
	}
	return scanner.Err()
}

func parseLine(line string) (string, string, bool) {
	line = strings.TrimPrefix(strings.TrimSpace(line), "export ")
	if line == "" || strings.HasPrefix(line, "#") {
		return "", "", false
	}
	key, value, found := strings.Cut(line, "=")
	key = strings.TrimSpace(key)
	if !found || key == "" {
		return "", "", false
	}
	value = strings.TrimSpace(value)
	if value != "" && strings.ContainsRune("'\"`", rune(value[0])) {
		if end := strings.IndexByte(value[1:], value[0]); end >= 0 {
			return key, value[1 : 1+end], true
		}
	}
	value, _, _ = strings.Cut(value, "#")
	return key, strings.TrimSpace(value), true
}
