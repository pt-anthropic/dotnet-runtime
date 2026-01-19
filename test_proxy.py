#!/usr/bin/env python3
"""
A simple HTTP proxy that requires Basic authentication.
Returns 407 Proxy Authentication Required when credentials are missing or invalid.

Usage: python3 test_proxy.py [port] [expected_username] [expected_password]
- port: Port to listen on (default: 8888)
- expected_username: Username to validate against (optional)
- expected_password: Password to validate against (optional)

If no username/password provided, proxy accepts any request with Proxy-Authorization header.
When valid auth is provided, forwards to the upstream proxy with hardcoded credentials.
"""

import sys
import socket
import threading
import base64
import ssl
import select

# Hardcoded upstream proxy (from environment)
UPSTREAM_PROXY_HOST = "21.0.0.169"
UPSTREAM_PROXY_PORT = 15004
UPSTREAM_PROXY_USERNAME = "container_container_015ZC47k9vRJeDBwggSQZYFi--claude_code_remote--snappy-twin-dual-st"
UPSTREAM_PROXY_PASSWORD = "jwt_eyJ0eXAiOiJKV1QiLCJhbGciOiJFUzI1NiIsImtpZCI6Iks3dlRfYUVsdXIySGdsYVJ0QWJ0UThDWDU4dFFqODZIRjJlX1VsSzZkNEEifQ.eyJpc3MiOiJhbnRocm9waWMtZWdyZXNzLWNvbnRyb2wiLCJvcmdhbml6YXRpb25fdXVpZCI6IjAxNTgyYzM1LTk5MzAtNDE0ZS05M2I5LTBkZDg1MjY3NWI0ZCIsImlhdCI6MTc2ODg0MzU5MSwiZXhwIjoxNzY4ODU3OTkxLCJhbGxvd2VkX2hvc3RzIjoiKiIsImlzX2hpcGFhX3JlZ3VsYXRlZCI6ImZhbHNlIiwiaXNfYW50X2hpcGkiOiJmYWxzZSIsInVzZV9lZ3Jlc3NfZ2F0ZXdheSI6ImZhbHNlIiwic2Vzc2lvbl9pZCI6InNlc3Npb25fMDFWSkhYRDNkWlJNYVVTUWJuN2NEcWpkIiwiY29udGFpbmVyX2lkIjoiY29udGFpbmVyXzAxNVpDNDdrOXZSSmVEQndnZ1NRWllGaS0tY2xhdWRlX2NvZGVfcmVtb3RlLS1zbmFwcHktdHdpbi1kdWFsLXN0In0.QZh4M8Zuefm69jgXaUAhuOoZmBMYby_wFIfQ9otDlwH0L9tgzHZu9Kyv_n_5aJgSQ9NR25UAB5v7OImG23yGZA"

# Expected credentials (set via command line)
expected_username = None
expected_password = None


def get_upstream_proxy_auth():
    """Get Base64 encoded credentials for upstream proxy."""
    creds = f"{UPSTREAM_PROXY_USERNAME}:{UPSTREAM_PROXY_PASSWORD}"
    return base64.b64encode(creds.encode()).decode()


def validate_auth(auth_header):
    """Validate Proxy-Authorization header against expected credentials."""
    if not auth_header:
        return False

    if not auth_header.startswith("Basic "):
        return False

    try:
        encoded = auth_header[6:]
        decoded = base64.b64decode(encoded).decode()

        if expected_username is None or expected_password is None:
            # No specific credentials required - accept any
            return True

        expected = f"{expected_username}:{expected_password}"
        return decoded == expected
    except Exception as e:
        print(f"Auth validation error: {e}")
        return False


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


def handle_connect(client_socket, host_port, headers):
    """Handle CONNECT method by tunneling through upstream proxy."""
    print(f"  -> CONNECT to {host_port}")

    try:
        # Connect to upstream proxy
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.connect((UPSTREAM_PROXY_HOST, UPSTREAM_PROXY_PORT))

        # Send CONNECT to upstream with its auth
        upstream_auth = get_upstream_proxy_auth()
        connect_request = (
            f"CONNECT {host_port} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Proxy-Authorization: Basic {upstream_auth}\r\n"
            f"\r\n"
        ).encode()
        upstream.sendall(connect_request)

        # Read upstream response
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = upstream.recv(4096)
            if not chunk:
                break
            response += chunk

        # Check if upstream accepted
        response_line = response.split(b"\r\n")[0].decode()
        print(f"  -> Upstream response: {response_line}")

        if b"200" in response.split(b"\r\n")[0]:
            # Send 200 to client
            send_200(client_socket)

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


def handle_http(client_socket, method, url, headers, body):
    """Handle regular HTTP request by forwarding through upstream proxy."""
    print(f"  -> Forwarding {method} {url}")

    try:
        # Connect to upstream proxy
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.connect((UPSTREAM_PROXY_HOST, UPSTREAM_PROXY_PORT))

        # Build request with upstream auth
        upstream_auth = get_upstream_proxy_auth()
        request = f"{method} {url} HTTP/1.1\r\n"
        request += f"Proxy-Authorization: Basic {upstream_auth}\r\n"

        for header_name, header_value in headers.items():
            # Skip client's proxy auth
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

        # Validate authentication
        if not validate_auth(auth_header):
            print("  -> 407 Proxy Authentication Required")
            send_407(client_socket)
            return

        print("  -> Authentication successful")

        # Handle request
        if method == "CONNECT":
            handle_connect(client_socket, url, headers)
        else:
            handle_http(client_socket, method, url, headers, body)

    except Exception as e:
        print(f"Error handling client: {e}")
    finally:
        try:
            client_socket.close()
        except:
            pass


def main():
    global expected_username, expected_password

    port = 8888

    if len(sys.argv) >= 2:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass

    if len(sys.argv) >= 4:
        expected_username = sys.argv[2]
        expected_password = sys.argv[3]
        print(f"Authentication required: username={expected_username}")
    else:
        print("No credentials specified - will accept any Proxy-Authorization header")

    # Create server socket
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(100)

    print(f"Test proxy listening on http://127.0.0.1:{port}/")
    print(f"Upstream proxy: {UPSTREAM_PROXY_HOST}:{UPSTREAM_PROXY_PORT}")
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
