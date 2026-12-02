package verify

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"math"
	"regexp"
	"strconv"
	"strings"
)

const ToleranceSeconds = 300

var integer = regexp.MustCompile(`^-?[0-9]+$`)

// TimestampInWindow reports whether the header holds an integer, and whether it is within the window.
func TimestampInWindow(header string, now int64) (valid bool, inRange bool) {
	if !integer.MatchString(header) {
		return false, false
	}
	// A value too large for a float parses as infinity, which is outside the window.
	seconds, _ := strconv.ParseFloat(header, 64)
	return true, math.Abs(float64(now)-seconds) <= ToleranceSeconds
}

// Signature checks every space separated token of the header against the
// signature of "{id}.{timestamp}.{body}" computed over the raw body bytes.
func Signature(secret, id, timestamp string, body []byte, header string) bool {
	encoded := strings.TrimPrefix(secret, "whsec_")
	key, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil || len(key) == 0 || strings.ContainsAny(encoded, "\r\n") {
		return false
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(id + "." + timestamp + "."))
	mac.Write(body)
	expected := []byte("v1," + base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	matched := false
	for _, token := range strings.Fields(header) {
		if hmac.Equal([]byte(token), expected) {
			matched = true
		}
	}
	return matched
}
