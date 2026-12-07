"""Verify saved sessions after a Compose replacement or a base-to-candidate server upgrade."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
from urllib.request import urlopen


def request(method, path, status, headers=None, payload=None):
    headers = dict(headers or {})
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload)

    connection = HTTPConnection("127.0.0.1", 8080, timeout=15)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status != status:
            raise SystemExit(f"{method} {path} returned {response.status}, expected {status}")
        content = response.read()
        return json.loads(content) if content else None, response.headers
    finally:
        connection.close()


def cookie_headers(cookies, headers):
    for value in headers.get_all("Set-Cookie", []):
        cookies.load(value)
    return {
        "Cookie": "; ".join(f"{key}={cookie.coded_value}" for key, cookie in cookies.items()),
        "X-XSRF-TOKEN": cookies["XSRF-TOKEN"].value,
    }


def verify_session(access_token, user_id):
    session, _ = request("GET", "/api/session", 200, {"Authorization": f"Bearer {access_token}"})
    if session["userId"] != user_id:
        raise SystemExit("The native session returned a different person")


def create_session(logs):
    code = re.search(r"enter the setup code ([A-Z2-9]{4}(?:-[A-Z2-9]{4}){2})", logs)
    if not code:
        raise SystemExit("First-run setup code was missing from the test server")

    cookies = SimpleCookie()
    _, antiforgery = request("GET", "/api/antiforgery", 204)
    person, signed_in = request("POST", "/api/setup", 201, cookie_headers(cookies, antiforgery), {
        "email": "native-smoke@example.test",
        "displayName": "Native smoke test",
        "password": secrets.token_urlsafe(24),
        "setupCode": code[1],
    })
    browser = cookie_headers(cookies, signed_in)
    issued, _ = request("POST", "/api/native/session", 200, browser)
    verify_session(issued["accessToken"], person["userId"])
    return browser, issued, person["userId"]


def verify_upgrade(browser, issued, user_id):
    account, _ = request("GET", "/api/session", 200, browser)
    if account["userId"] != user_id:
        raise SystemExit("The browser session returned a different person")
    verify_session(issued["accessToken"], user_id)
    renewed, _ = request("POST", "/api/native/refresh", 200, payload={"refreshToken": issued["refreshToken"]})
    verify_session(renewed["accessToken"], user_id)


@contextmanager
def ready_server(assembly, environment, directory):
    assembly = assembly.resolve(strict=True)
    with tempfile.TemporaryFile(mode="w+", dir=directory) as log:
        server = subprocess.Popen(["dotnet", assembly], cwd=assembly.parent, env=environment, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise SystemExit(f"{assembly} exited before readiness with code {server.returncode}")
                try:
                    with urlopen("http://127.0.0.1:8080/health/ready", timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.25)
            else:
                raise SystemExit(f"{assembly} did not become ready")
            # A private copy avoids changing the child's output offset while it is running.
            yield os.pread(log.fileno(), log.tell(), 0).decode()
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upgrade", nargs=2, type=Path, metavar=("BASE_DLL", "CANDIDATE_DLL"))
    args = parser.parse_args()
    if args.upgrade:
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, ASPNETCORE_URLS="http://127.0.0.1:8080",
                               DataProtection__KeyPath=f"{directory}/keys", Files__Path=f"{directory}/files")
            with ready_server(args.upgrade[0], environment, directory) as logs:
                session = create_session(logs)
            with ready_server(args.upgrade[1], environment, directory):
                verify_upgrade(*session)
    else:
        logs = subprocess.check_output(["docker", "compose", "logs", "--no-color", "drover"], text=True)
        session = create_session(logs)
        subprocess.run(["docker", "compose", "down"], check=True)
        subprocess.run(["docker", "compose", "up", "-d", "--wait", "--wait-timeout", "180", "--no-build"], check=True)
        verify_upgrade(*session)
    print("The existing account, browser cookie, native session and refresh credential survived the upgrade.")


if __name__ == "__main__":
    main()
