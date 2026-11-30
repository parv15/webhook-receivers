package config

import (
	"bufio"
	"fmt"
	"os"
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
}

func Load() (Config, error) {
	if err := LoadDotEnv(".env"); err != nil {
		return Config{}, err
	}
	days, err := strconv.Atoi(get("RETENTION_DAYS", "30"))
	if err != nil || days < 0 {
		return Config{}, fmt.Errorf("RETENTION_DAYS must be a whole number of days, 0 or more")
	}
	return Config{
		WebhookSecret: get("SENT_DM_WEBHOOK_SECRET", ""),
		APIKey:        get("SENT_DM_API_KEY", ""),
		AdminToken:    get("ADMIN_TOKEN", ""),
		DatabasePath:  get("DATABASE_PATH", "./data/events.db"),
		RetentionDays: days,
		Port:          get("PORT", "8080"),
	}, nil
}

func get(key, fallback string) string {
	if value, ok := os.LookupEnv(key); ok {
		return value
	}
	return fallback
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
	line = strings.TrimSpace(line)
	if line == "" || strings.HasPrefix(line, "#") {
		return "", "", false
	}
	line = strings.TrimSpace(strings.TrimPrefix(line, "export "))
	key, value, found := strings.Cut(line, "=")
	key = strings.TrimSpace(key)
	if !found || key == "" {
		return "", "", false
	}
	value = strings.TrimSpace(value)
	if n := len(value); n >= 2 && (value[0] == '"' || value[0] == '\'') && value[n-1] == value[0] {
		return key, value[1 : n-1], true
	}
	if i := strings.Index(value, " #"); i >= 0 {
		value = strings.TrimSpace(value[:i])
	}
	return key, value, true
}
