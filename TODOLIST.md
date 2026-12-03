# curl_cffi 对齐 todolist

逐项记录「已对齐 / 待对齐」。基准是本机实测的 `curl_cffi 0.15.0`：
每项差距都用 `inspect` / 直接调用对照过，结论固化在
`tests/test_curl_cffi_parity.py` 与 `tests/test_gap_closure.py` 的断言里。

图例：`[x]` 已对齐并有测试；`[~]` 有意不做 / 受引擎 ABI 限制（附原因）。

## 层 1：符号与签名

- [x] `Session.request()`：curl_cffi 的 32 个参数名全含，默认值逐个一致
      （`timeout=NOT_SET`、`quote=""`、`max_recv_speed=0`）
- [x] 模块级 `request(method, url, thread=None, curl_options=None, debug=None, **kwargs)`
      与 curl_cffi 同名同序；`get/post/...` 一致
- [x] 模块导出名：`dir()` 对比后 0 缺失（含子模块属性 `session`、`cookies`、
      `headers`、`models`、`websockets`、`impersonate`）
- [x] 常量：`CurlOpt`、`CurlInfo`、`CurlMOpt`、`CurlFollow`、`CurlHttpVersion`、
      `CurlSslVersion`、`CurlECode` 导出，值是 libcurl 的数值
      （`CurlOpt.URL=10002`、`CurlECode.OPERATION_TIMEDOUT=28`…）
- [x] `config_warnings()`、`is_pro()` 可调用
- [x] `Session` / `AsyncSession` / `Response` / `WebSocket` / `AsyncWebSocket` /
      `Cookies` / `Headers` 的方法名：0 缺失
- [x] 异常类全套 + 继承关系 + `.code`；`JSONDecodeError` 同时是 `ValueError`
- [x] `NOT_SET` 哨兵（`requests_core.NOT_SET` 与 `.utils.NOT_SET` 同一个）
- [x] `BrowserType` 枚举与 `BrowserTypeLiteral` 的全部预设/别名
- [x] `WebSocket.__init__` 的形参与 curl_cffi 完全相同（首参 `curl`）

### 构造器

- [x] `Session(debug=)`、`Session(discard_cookies=)`、`Session(response_class=)`、
      `Session(thread="gevent"/"eventlet")`、`Session(use_thread_local_curl=)`、
      `Session(curl=)`
- [x] `Session(curl_obj)` 作为第一个位置参数（非 `str` 视为 handle，
      profile 落回默认；两个包的句柄不通用，只接形状）
- [x] `AsyncSession(loop=, async_curl=, max_clients=)`；`request` 走有界线程池
- [x] `Cookies(CookieJar)`、`Cookies(pairs)`、`Cookies(Cookies)`

## 层 2：语义 / 行为

- [x] 会话默认值：`timeout=30`、`max_redirects=30`（curl_cffi 的一致值）
- [x] `allow_redirects=None` 走会话策略；`False` 在临时 handle 路径也生效；
      **`False` 时不再发 `max_redirects`**（引擎里它会覆盖 opt-out）
- [x] 默认 `max_redirects=30` 不发给引擎：引擎自己的 `max_redirects` 会另装一套
      follow 策略且不记 hop 历史（`Response.history` 就来自那份历史）
- [x] 模块级 `allow_redirects=` / `max_redirects=` 作为「该次请求的会话值」
      生效，不被模块自己的临时会话默认覆盖
- [x] `params` 保留重复键；会话 params 与逐请求合并
- [x] 会话属性可修改并生效（`headers` `auth` `params` `verify` `timeout` `proxies`
      `impersonate` `allow_redirects` `max_redirects` `default_headers`
      `default_encoding`）
- [x] `session.stream()` 是 `@contextmanager`（curl_cffi 的真实形状：
      `with ... as r:` 可用）；`AsyncSession.stream` 是
      `@asynccontextmanager`
- [x] `extra_fp=` 接受 dict 与 `ExtraFingerprints`
- [x] `http_version=` 支持 `v1` `v2` `v3` `v3only` `v2tls`
      `v2_prior_knowledge` 与 `CurlHttpVersion` 整数；`v3`/`v3only` 走 QUIC，
      `v3only` 严格、`v3` 会回落到 h2/h1（引擎的请求选项无回落开关，已发 warning）
- [x] `quote=False` 完全不重写 URL
- [x] `Session.cookies` 是 curl_cffi 的 `Cookies`（可写属性，赋任意输入会被包成
      `Cookies`）；响应里的 `Set-Cookie` 会折回会话 jar（`discard_cookies=False` 时）
- [x] `Cookies.get_dict(domain=, path=)` 真正按域/路径过滤；`get()` 歧义抛
      `CookieConflict`；`__Secure-`/`__Host-` 前缀规则会 warn 并改写成浏览器语义；
      非 ASCII 值 warn 并剥离
- [x] `Headers` 保留重复名字，`raw` 是 `[(bytes, bytes|None)]`，`items()`
      按 curl_cffi 逗号合并；接受 `["Name: value"]` 列表、`Headers`、bytes 键值、
      `encoding=` 参数（ascii → utf-8 → iso-8859-1 探测）
- [x] `Response.encoding` 首次读后缓存，`text` 之后赋值抛 ValueError；
      优先级 charset → `default_encoding`；callable 返回 codec 名或**直接返回解码文本**
      都支持
- [x] 非 UTF-8 响应体在设编码前读 `text` 抛 `ValueError`
- [x] `Response.content`、`elapsed`、`request_size`、`response_size`、
      `cookies`、`history` 都是可在 `vars()` 里看到的实例属性
- [x] `Response.http_version` 是 curl 的版本号（HTTP/1.1→2、HTTP/2→3、HTTP/3→30），
      可读形式在 `version_text`
- [x] `WsCloseCode` 是 `IntEnum`，成员与 curl_cffi 齐全（含别名旧拼写）
- [x] `CurlWsFlag` 是 libcurl 的位值（TEXT=1 … OFFSET=32）
- [x] `WebSocketRetryStrategy` 字段 `retry/delay/count/codes`
- [x] `WebSocket.recv()` 返回 `(bytes, flags)`；`recv_str()` / `recv_json()` /
      `recv_fragment()` 同形；原始帧字典保留为 `frames()`
- [x] `WebSocket.send()` 返回字节数并按 flags 选 text/binary；`ping()` 用 PING 位
- [x] `run_forever()` / `ws_connect()` 调用 socket 上赋的回调（on_open、
      on_message、on_close、on_error、on_data），`on_close(ws, code, reason)`
- [x] `RetryStrategy` 校验：负 `count/delay/jitter`、非
      `linear|exponential` 的 `backoff` 抛 ValueError
- [x] `trust_env`、`no_system_proxy`、`verify="ca.pem"`、`REQUESTS_CA_BUNDLE`
- [x] 错误分类（DNS/TLS/超时/重定向/协议）+ `advice()`
- [x] `perk=`：明确抛 `ValueError`（引擎无 PERK 解析器）

## 层 3：只差引擎 ABI 的部分（本仓库内做到最接近）

- [~] **真异步**：引擎 ABI 是同步阻塞契约，`AsyncSession` 用线程池
      （`max_clients` 有界）。真正的 `curl_multi` 等价要扩 ABI。
- [~] **`iter_content` 边收边用**：ABI 3 的 chunk 回调是通的，`stream=True`
      确实逐块收；但 curl_cffi 的 `Response` 形状要求完整 body，要做到
      「边到边迭代」得把数据源换成回调队列，会破坏同形 API。
- [~] `Response.history`：curl_cffi 的 `history` 目前恒为空列表（它自己的
      `_parse_response` 有 `TODO: history urls`）；本包按 `status_code`/`url`/
      `headers` 填，属于超出对齐。
- [~] `thread="gevent"/"eventlet"`：接受并 warning（引擎调用本身已阻塞，
      换线程池没有收益）。
- [~] `curl_options=`：接受并 warning（ABI 没有裸 libcurl 选项透传口）。
- [~] `perk=`：引擎没有 PERK 解析器，抛 ValueError。
- [~] `http_version="v3"` 的「h3 失败后回落 h2/h1」：引擎的请求级 h3 选项只
      有严格模式，已发 warning 说明。

## 验证

```bash
python3 -m pytest -q          # 317 passed, 78 skipped（联网用例默认跳过）
python3 scripts/api_audit.py  # ABI 函数 / Python 公开面逐项对照
```
