#!/usr/bin/env python3
"""
A simple HTTP proxy that requires Basic authentication.
Returns 407 Proxy Authentication Required when credentials are missing.
Forwards the provided credentials to the upstream proxy.

Usage: python3 test_proxy.py [port]
- port: Port to listen on (default: 8888)

The proxy requires a Proxy-Authorization header and forwards it to upstream.
Reads upstream proxy host/port from UPSTREAM_PROXY env var or HTTP_PROXY.
"""

import sys
import socket
import threading
import os
import re


def get_upstream_proxy():
    """Get upstream proxy host and port from environment variables."""
    # Try UPSTREAM_PROXY first, then fall back to HTTP_PROXY/HTTPS_PROXY
    proxy_url = os.environ.get("UPSTREAM_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""

    # Parse the proxy URL to extract host and port
    # Format: http://[user:pass@]host:port
    match = re.search(r'@?([^@/:]+):(\d+)/?$', proxy_url)
    if match:
        return match.group(1), int(match.group(2))

    # Default fallback
    return "21.0.0.251", 15004


UPSTREAM_PROXY_HOST, UPSTREAM_PROXY_PORT = get_upstream_proxy()


def send_407(client_socket):
    """Send 407 Proxy Authentication Required response."""
    response = (
        b"HTTP/1.1 407 Proxy Authentication Required\r\n"
        b"Proxy-Authenticate: Basic realm=\"TestProxy\"\r\n"
        b"Content-Length: 0\r\n"
        b"Connection: close\r\n"
        b"\r\n"
    )
    try:
        client_socket.sendall(response)
    except Exception as e:
        print(f"Error sending 407: {e}")


def send_200(client_socket):
    """Send 200 Connection Established response."""
    response = b"HTTP/1.1 200 Connection Established\r\n\r\n"
    try:
        client_socket.sendall(response)
    except Exception as e:
        print(f"Error sending 200: {e}")


def relay_data(source, dest):
    """Relay data between two sockets."""
    try:
        while True:
            data = source.recv(8192)
            if not data:
                break
            dest.sendall(data)
    except Exception:
        pass


def handle_connect(client_socket, host_port, auth_header):
    """Handle CONNECT method by tunneling through upstream proxy."""
    print(f"  -> CONNECT to {host_port}")

    try:
        # Connect to upstream proxy
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.settimeout(30)  # 30 second timeout
        upstream.connect((UPSTREAM_PROXY_HOST, UPSTREAM_PROXY_PORT))
        print(f"  -> Connected to upstream")

        # Send CONNECT to upstream, forwarding the client's auth
        connect_request = (
            f"CONNECT {host_port} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Proxy-Authorization: {auth_header}\r\n"
            f"\r\n"
        ).encode()
        upstream.sendall(connect_request)
        print(f"  -> Sent CONNECT request to upstream")

        # Read upstream response
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = upstream.recv(4096)
            print(f"  -> Received {len(chunk)} bytes from upstream")
            if not chunk:
                break
            response += chunk

        # Check if upstream accepted
        response_line = response.split(b"\r\n")[0].decode()
        print(f"  -> Upstream response: {response_line}")

        if b"200" in response.split(b"\r\n")[0]:
            # Send 200 to client
            send_200(client_socket)

            # Clear timeouts for relay - use blocking sockets
            upstream.settimeout(None)
            client_socket.settimeout(None)

            # Relay traffic bidirectionally
            client_to_upstream = threading.Thread(target=relay_data, args=(client_socket, upstream))
            upstream_to_client = threading.Thread(target=relay_data, args=(upstream, client_socket))

            client_to_upstream.start()
            upstream_to_client.start()

            client_to_upstream.join()
            upstream_to_client.join()
        else:
            # Forward upstream error to client
            client_socket.sendall(response)

        upstream.close()
    except Exception as e:
        print(f"  -> CONNECT error: {e}")
        error_response = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
        try:
            client_socket.sendall(error_response)
        except:
            pass


def handle_http(client_socket, method, url, headers, body, auth_header):
    """Handle regular HTTP request by forwarding through upstream proxy."""
    print(f"  -> Forwarding {method} {url}")

    try:
        # Connect to upstream proxy
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.connect((UPSTREAM_PROXY_HOST, UPSTREAM_PROXY_PORT))

        # Build request, forwarding client's auth to upstream
        request = f"{method} {url} HTTP/1.1\r\n"
        request += f"Proxy-Authorization: {auth_header}\r\n"

        for header_name, header_value in headers.items():
            # Skip client's proxy auth (we already added it)
            if header_name.lower() != "proxy-authorization":
                request += f"{header_name}: {header_value}\r\n"

        request += "\r\n"

        upstream.sendall(request.encode())
        if body:
            upstream.sendall(body)

        # Relay response back
        while True:
            data = upstream.recv(8192)
            if not data:
                break
            client_socket.sendall(data)

        upstream.close()
    except Exception as e:
        print(f"  -> Forward error: {e}")
        error_response = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
        try:
            client_socket.sendall(error_response)
        except:
            pass


def handle_client(client_socket, client_addr):
    """Handle a client connection."""
    print(f"Connection from {client_addr}")

    try:
        # Read request
        request_data = b""
        while b"\r\n\r\n" not in request_data:
            chunk = client_socket.recv(4096)
            if not chunk:
                return
            request_data += chunk

        # Parse headers
        header_end = request_data.index(b"\r\n\r\n")
        header_part = request_data[:header_end].decode()
        body = request_data[header_end + 4:]

        lines = header_part.split("\r\n")
        request_line = lines[0]
        print(f"Request: {request_line}")

        parts = request_line.split(" ")
        if len(parts) < 3:
            return

        method = parts[0]
        url = parts[1]

        # Parse headers
        headers = {}
        auth_header = None
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                name = name.strip()
                value = value.strip()
                headers[name] = value
                if name.lower() == "proxy-authorization":
                    auth_header = value

        # Check if auth header is present (required)
        if not auth_header:
            print("  -> 407 Proxy Authentication Required (no auth header)")
            send_407(client_socket)
            return

        print("  -> Auth header present, forwarding to upstream")

        # Handle request
        if method == "CONNECT":
            handle_connect(client_socket, url, auth_header)
        else:
            handle_http(client_socket, method, url, headers, body, auth_header)

    except Exception as e:
        print(f"Error handling client: {e}")
    finally:
        try:
            client_socket.close()
        except:
            pass


def main():
    port = 8888

    if len(sys.argv) >= 2:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass

    # Create server socket
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(100)

    print(f"Test proxy listening on http://127.0.0.1:{port}/")
    print(f"Upstream proxy: {UPSTREAM_PROXY_HOST}:{UPSTREAM_PROXY_PORT}")
    print("Returns 407 if no Proxy-Authorization header, otherwise forwards credentials to upstream")
    print("Press Ctrl+C to stop")

    try:
        while True:
            client_socket, client_addr = server.accept()
            thread = threading.Thread(target=handle_client, args=(client_socket, client_addr))
            thread.daemon = True
            thread.start()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.close()


if __name__ == "__main__":
    main()
