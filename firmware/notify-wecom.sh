#!/usr/bin/env bash
# Keep the endpoint out of shell traces and child process environments.
set +avx
set -euo pipefail
unset endpoint
export LC_ALL=C

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

[[ $# == 1 && -n $1 ]] || fail 'Usage: notify-wecom.sh "message"'
script=$(realpath -- "$0")
file=${script%/*}/../private/rg500l-notify-webhook

# Check the opened inode as well, in case the file was replaced before open.
metadata='%A:%u:%d:%i'
identity=$(stat -c "$metadata" -- "$file" 2>/dev/null) || fail 'Cannot inspect webhook file.'
[[ -r $file && $identity == "-rw-------:$EUID:"* ]] ||
    fail 'Webhook must be a readable regular file owned by this user with mode 0600.'
exec 3<"$file" || fail 'Cannot open webhook file.'
[[ $(stat -Lc "$metadata" /dev/fd/3) == "$identity" ]] || fail 'Webhook file changed while opening.'

# A NUL terminator is invalid. At EOF, read retains all bytes including newlines.
if IFS= read -r -d '' endpoint <&3; then
    fail 'Invalid webhook URL.'
fi
exec 3<&-
endpoint=${endpoint%$'\n'}
prefix='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='
[[ $endpoint =~ ^"$prefix"[A-Za-z0-9._~-]+$ ]] || fail 'Invalid webhook URL.'

payload=$(jq -cn --arg content "$1" '{msgtype: "text", text: {content: $content}}') ||
    fail 'Cannot encode WeCom message.'

# Append the numeric HTTP status as a second JSON value after the response body.
error=$(
    curl --disable --silent --config - --connect-timeout 5 --max-time 15 \
        --header 'Content-Type: application/json' --data-binary "$payload" \
        --write-out $'\n%{http_code}\n' <<<"url = \"$endpoint\"" 2>/dev/null |
        jq -rs '
            if length != 2 or (.[1] | type) != "number" then "Invalid WeCom response."
            elif .[1] < 200 or .[1] >= 300 then "WeCom returned HTTP \(.[1])."
            elif (.[0].errcode | type) != "number" then "Invalid WeCom errcode."
            elif .[0].errcode != 0 then "WeCom returned errcode \(.[0].errcode)."
            else empty end' 2>/dev/null
) || fail 'WeCom transfer failed or returned invalid JSON.'
[[ -z $error ]] || fail "$error"
