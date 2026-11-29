"""本地模拟校园网认证页，用于验证浏览器填表流程。"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

USERNAME = "20230001"
PASSWORD = "test1234"

LOGIN_PAGE = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>校园网认证</title></head>
<body>
  <h1>校园网认证</h1>
  <form method="post" action="/login">
    <label>学号 <input name="username" placeholder="请输入学号" autocomplete="username"></label>
    <label>密码 <input type="password" name="password" placeholder="请输入密码"></label>
    <label>运营商
      <select name="operator">
        <option value="cmcc">中国移动</option>
        <option value="unicom">中国联通</option>
        <option value="telecom">中国电信</option>
      </select>
    </label>
    <label><input type="checkbox" name="agree"> 我已阅读并同意校园网使用协议</label>
    <button type="submit">登录</button>
  </form>
</body>
</html>"""

SUCCESS_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>登录成功</title></head>
<body><h1>登录成功</h1><p>已连接校园网。</p><a href="/logout">注销</a></body></html>"""

ERROR_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>认证失败</title></head>
<body><h1>认证失败</h1><p>密码错误，请重试。</p><a href="/">返回</a></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args) -> None:
        pass

    def _send(self, body: str, status: int = 200) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/login"):
            self._send(LOGIN_PAGE)
        elif self.path == "/logout":
            self._send(LOGIN_PAGE)
        else:
            self._send("not found", 404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        fields = parse_qs(body)
        username = (fields.get("username") or [""])[0]
        password = (fields.get("password") or [""])[0]
        operator = (fields.get("operator") or [""])[0]
        if username == USERNAME and password == PASSWORD and operator == "cmcc":
            self._send(SUCCESS_PAGE)
        else:
            self._send(ERROR_PAGE)


def start_server(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, actual_port = server.server_address[:2]
    return server, thread, f"http://{host}:{actual_port}/"


if __name__ == "__main__":
    srv, thread, url = start_server(8765)
    print(f"mock portal: {url}")
    try:
        thread.join()
    except KeyboardInterrupt:
        srv.shutdown()
