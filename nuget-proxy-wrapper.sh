#!/bin/bash
#
# NuGet Proxy Wrapper Script
# This script sets up the test proxy and configures NuGet to use it
# for authenticated proxy access to NuGet feeds.
#

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROXY_SCRIPT="$SCRIPT_DIR/test_proxy.py"
PROXY_PORT=8889
PROXY_LOG="/tmp/nuget_proxy.log"

# Check if test proxy script exists
if [[ ! -f "$PROXY_SCRIPT" ]]; then
    echo "Error: test_proxy.py not found at $PROXY_SCRIPT" >&2
    exit 1
fi

# Function to start the proxy
start_proxy() {
    # Check if proxy is already running
    if lsof -i :$PROXY_PORT -sTCP:LISTEN >/dev/null 2>&1; then
        echo "Test proxy already running on port $PROXY_PORT"
        return 0
    fi

    # Start the proxy
    echo "Starting test proxy on port $PROXY_PORT..."
    python3 "$PROXY_SCRIPT" $PROXY_PORT > "$PROXY_LOG" 2>&1 &

    # Wait for proxy to start
    for i in {1..10}; do
        if lsof -i :$PROXY_PORT -sTCP:LISTEN >/dev/null 2>&1; then
            echo "Test proxy started successfully"
            return 0
        fi
        sleep 0.5
    done

    echo "Error: Failed to start test proxy" >&2
    cat "$PROXY_LOG" >&2
    return 1
}

# Function to extract credentials from HTTP_PROXY
extract_credentials() {
    local proxy_url="${HTTP_PROXY:-${http_proxy:-}}"

    if [[ -z "$proxy_url" ]]; then
        echo "Error: HTTP_PROXY environment variable not set" >&2
        return 1
    fi

    # Extract username and password from URL
    # Format: http://username:password@host:port
    local user_info=$(echo "$proxy_url" | sed -n 's|http://\([^@]*\)@.*|\1|p')

    if [[ -z "$user_info" ]]; then
        echo "Error: No credentials found in HTTP_PROXY URL" >&2
        return 1
    fi

    # Split by first colon (username:password)
    local username="${user_info%%:*}"
    local password="${user_info#*:}"

    echo "$username:$password"
}

# Main function
main() {
    # Start the proxy
    start_proxy

    # Get credentials from original HTTP_PROXY
    local credentials
    credentials=$(extract_credentials) || exit 1

    # URL-encode the credentials for the proxy URL
    local encoded_creds
    encoded_creds=$(python3 -c "import urllib.parse; print(urllib.parse.quote('$credentials', safe=''))")

    # Set up environment for NuGet to use the test proxy
    # Note: The test proxy will forward these credentials to the upstream proxy
    export HTTP_PROXY="http://${credentials}@127.0.0.1:$PROXY_PORT"
    export HTTPS_PROXY="http://${credentials}@127.0.0.1:$PROXY_PORT"
    export http_proxy="$HTTP_PROXY"
    export https_proxy="$HTTPS_PROXY"

    # Clear NO_PROXY to ensure all traffic goes through proxy
    export NO_PROXY=""
    export no_proxy=""

    # Disable OCSP/CRL revocation checks that may fail through proxy
    # These checks don't always use the proxy properly
    export DOTNET_SYSTEM_NET_HTTP_USESOCKETSHTTPHANDLER=1
    export NUGET_CERT_REVOCATION_MODE=offline

    echo "Proxy configured. Running: $@"
    echo "HTTP_PROXY=${HTTP_PROXY:0:60}..."

    # Run the requested command
    exec "$@"
}

# If no arguments, just start proxy and print status
if [[ $# -eq 0 ]]; then
    start_proxy
    echo ""
    echo "Test proxy is running on port $PROXY_PORT"
    echo "To use with dotnet, run:"
    echo "  $0 ./dotnet.sh restore <project>"
    exit 0
fi

main "$@"
