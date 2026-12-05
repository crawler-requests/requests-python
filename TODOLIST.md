# curl_cffi 对齐 todolist

逐项记录「已对齐 / 待对齐」。基准是本机实测的 `curl_cffi 0.15.0`：
每项差距都用 `inspect` / 直接调用对照过，结论固化在
`tests/test_curl_cffi_parity.py` 与 `tests/test_gap_closure.py` 的断言里。

图例：`[x]` 已对齐并有测试；`[~]` 有意不做 / 受引擎 ABI 限制（附原因）。

## 层 0：符号全量对齐（"curl_cffi 有的必须有"）

以本机 curl_cffi 0.15 为准，**17 组模块**逐一比对后**零缺失**
（含 `aio`、`const`、`curl`、`cli`、`__version__` 与全部 `requests.*` 子模块）：

- [x] 包级：`Curl` / `AsyncCurl` / `ffi` / `CurlError` / `__version__` /
      `CurlCffiWarning` / `BaseSession` / `CurlMorsel` / `BaseSessionParams` /
      `StreamRequestParams` / `DEFAULT_*` 九个预设 / `TLS_*` 表 /
      `HttpVersionLiteral` / `RetryBackoff` / `NotSetType` / `ExtraFpDict`
- [x] `requests_core.curl`（curl_cffi 的低层模块）：`CURLINFO_*` 调试类型常量、
      `CURL_READFUNC_*` / `CURL_WRITEFUNC_*` 回调返回码、`slist_to_list`、
      `ensure_int`、`bytes_to_hex`、各回调桩、`ffi`
- [x] `requests_core.const`：`CurlIpResolve`、`CurlWsFlag`
- [x] `requests_core.utils`：`requote_uri` / `update_url_params` /
      `normalize_http_version` / `normalize_browser_type` / `update_header_line` /
      `peek_queue` / `peek_aio_queue` / `set_*_options` / `toggle_extension(s)` /
      `code2error` / `config_warnings` / `is_pro`
- [x] `requests_core.cli`：`main` / `build_parser` / `process_url` /
      `parse_request_items` / `parse_http_file` / `print_doctor` / `ParsedItems` /
      `SUPPORTED_METHODS` / `handle_request` / `handle_run`
- [x] 子模块按 curl_cffi 的做法 re-export 顶层名（`session`/`cookies`/`headers`/
      `models`/`utils`/`websockets`/`impersonate`）
- [x] **异常层次与 curl_cffi 一致**：`RequestException → CurlError → OSError`，
      所以 `except OSError` / `except CurlError` 都能接住请求错误；
      `IncompleteRead → HTTPError`、`InvalidProxyURL → InvalidURL` 也已对齐
- [x] **`requests_core.aio`**：`AsyncCurl`、`CURLMSG_*`/`CURLPIPE_*`/`CURL_CSELECT_*`/
      `CURL_POLL_*`/`CURL_SOCKET_*`（libcurl 原值）、`get_selector`、
      `socket_function`/`timer_function` 回调桩
- [x] **`requests_core.const`**：九个枚举（值逐个相同）
- [x] **httpie 风格 CLI**：`requests-core get URL Header:V param==v field=v
      field:=json @file +cookie=v`、`--json/--form/--multipart`、
      `--headers/--body/--verbose/--download/-o`、`--http1.1/--http2/--http3`、
      `--impersonate`、`run FILE`、`doctor`；`pip install` 同时注册 `curl-cffi`
      命令名，旧脚本不用改
- [x] **`Session.executor`**：真实的 `ThreadPoolExecutor(max_workers=32)`，
      随会话关闭

- [x] **九个 curl 枚举逐项相同**（成员与数值都对）：`CurlOpt`（341 项）、
      `CurlInfo`（71）、`CurlMOpt`、`CurlFollow`、`CurlHttpVersion`、
      `CurlSslVersion`、`CurlECode`（102）、`CurlWsFlag`、`CurlIpResolve`
- [x] utils 的 `requote_uri` / `update_url_params` / `update_header_line` /
      `peek_queue` / `is_absolute_url` 与本机 curl_cffi 逐例同结果

验证：`tests/test_gap_closure.py::test_every_curl_cffi_symbol_exists_at_every_level`
与 `::test_every_curl_cffi_method_and_parameter_exists` 把结论固化成断言。

## 封装层对齐（与 curl_cffi 的语义级差异）

本轮按「行为/对象形状」逐项比对后修正的封装缺陷：

- [x] **`Response.cookies` 来源**：与 curl_cffi 一样从响应的 `Set-Cookie` 解析
      （`SimpleCookie`），所以裸 `Set-Cookie: sid=x` 的 `domain` 是空串，而不是
      连接的主机名；会话 jar 仍折入引擎 jar，保住 HttpOnly/过期时间
- [x] **请求级 `cookies=` 持久化**：与 `update_cookies_from_curl` 一致，合并进
      会话 jar，后续请求继续发送；同名覆盖
- [x] **非法头名丢弃而非致命**：非 RFC 7230 token（含空格/冒号）的头名只告警
      一次并跳过，请求照常 200（curl 也是如此）；头值里的换行仍然拒绝（防头注入）
- [x] **`Response.history` 元素是 `Response` 对象**，支持
      `history[0].status_code`（curl_cffi 的 history 恒为空，其源码有 TODO）
- [x] **`interface=` 接受 IP**：`CURLOPT_INTERFACE` 可传 `lo` / `127.0.0.1` /
      `if!name`，引擎只绑定接口名，故 Python 层把 IPv4 解析成承载它的接口
- [x] **`cert=` 文件缺失不再致命**：libcurl 只在 TLS 握手时才读，http 请求照常

- [x] **`Headers` 迭代小写化**：`list(headers)`/`keys()`/`items()` 与 curl_cffi 一样
      以小写产出，原样拼写保留在 `.raw` 与 `.multi_items()`
- [x] **`Response.request.headers` 是 `Headers`**（不是 dict），`get_list()` 可用
- [x] **`.text` 对二进制体用 `errors="replace"`**：与 curl_cffi 一样得到 U+FFFD
      字符串而不是抛 `BinaryBodyError`；`.content` 仍是精确字节
- [x] **`raise_for_status()` 抛 `HTTPError` 本身**（而不是子类 `HTTPStatusError`），
      使 `type(error).__name__` 与 curl_cffi 相同

### 已知边界（引擎侧，不改）

- `header_size` / `response_size` / `request_size` 在重定向链上 curl 累加整条链，
  本包只报最后一段。引擎的 redirect log 只记 `status\turl`，要累加需在 policy
  里记录每跳的字节数——统计类字段，用户极少依赖，暂不改引擎。
- `request.headers` curl 留空（未填充），本包填了实际发送的 14 个头（超集）。
- 非流式响应的 `iter_content` / `iter_lines` / `decode_unicode`：curl 抛
  AssertionError / NotImplementedError，本包可用（超集）。
- 响应头名的原始大小写：`reqwest` 的 `HeaderMap` 在引擎侧即规范化为小写，
  所以响应头 `multi_items()` 给 `x-multi` 而 curl 给 `X-Multi`——原拼写在
  到达本层之前已丢失，需换 HTTP 栈才能修。

## 迁移成本：同一件事的多种写法都可用

curl_cffi 用户不用改习惯，以下几种写法在本包都成立（均有 parametrised 测试）：

| 场景 | 支持的写法 |
|---|---|
| 供给 cookie | `Session(cookies={...})`、`session.cookies = {...}`、`session.cookies["k"]=v`、`session.cookies.update({...})`、传 `CookieJar` |
| 供给 header | `headers={...}`、`headers=Headers(...)`、`headers=[("K","V")]`、`session.headers.update(...)`、`session.headers["k"]=v` |
| 供给 params | 构造器 `params=`、`session.params = {...}`、逐请求、dict、list of pairs、覆盖已有 query |
| 认证 | `auth=(u,p)` 构造器 / 赋值 / 逐请求；显式 `Authorization` 头优先 |
| 超时 | `timeout=5`、`timeout=(connect, read)`、`timeout=None` |
| 指定预设 | `impersonate="chrome146"`、`impersonate=BrowserType.chrome146`、`session.impersonate = ...` |
| 发流式请求 | `with session.stream(...)`、`get(stream=True)`、`request(stream=True)` |
| 请求动词 | 模块级 `get/post/...` 与 `Session(...).get/...` 等价；`request("get", ...)` 小写也认 |

会话默认属性形状也对齐（`params is None`、`proxies == {}`、`retry` 是 `RetryStrategy`）。
`Session.request` 的 34 个关键字全部经 `session.get()` / 模块动词透传。

## 超越 curl_cffi 的项（实测计分板）

| 能力 | curl_cffi 0.15 | 本包 |
|---|---|---|
| `Response` pickle / deepcopy | ✗（持有 cffi 句柄） | ✓（400+ 字段完整往返） |
| 流式 `iter_content(chunk_size)` | ✗（警告后整块给 1 片） | ✓（真按 n 字节切） |
| 非流式 `iter_content` | ✗（AssertionError） | ✓ |
| `decode_unicode=True` | ✗（NotImplementedError） | ✓ |
| `Response.history` | 恒 `[]`（源码 TODO） | ✓ 真实 hop |
| `files=` multipart | ✗（NotImplementedError） | ✓ |
| `Cookies.set(expires=, http_only=)` | ✗（无此参数） | ✓ |
| 300 并发异步请求 | 1.02 s（线程池） | 0.34 s（ABI 5 job） |
| 错误消息 | curl 原始文本 | 带参数名与修复提示 |
| `Session.terminate()` / `download()` / `wire_profile` | ✗ | ✓ |

**行为矩阵**：25 个常见场景（请求/响应/cookie/auth/重定向/各动词）与本机
curl_cffi **逐项零差异**。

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
- [x] `AsyncWebSocket.__init__` 的 15 个形参与 curl_cffi 完全相同
      （`(session, curl, autoclose, debug, recv_queue_size, …, block_on_recv_queue_full)`）；
      单参 `AsyncWebSocket(socket)` 的本包旧形式仍然可用
- `Session` 第一个位置参数本包叫 `profile`（curl_cffi 叫 `curl`）：两个包的句柄
      不通用，`Session(curl_obj)` 已接受并忽略；`profile=` 是本包文档与示例在用的
      写法，保留它比改名更有价值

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

## 层 3：已通过扩 ABI 补齐（引擎 ABI 5，2026-12-03）

- [x] **真异步**：引擎新增 `rci_request_start` / `rci_request_poll` /
      `rci_request_job_free`（ABI 5）。请求跑在库自己的线程上，`AsyncSession`
      从事件循环轮询 job，**不再占用线程池**；job 持有所属句柄的引用计数，
      调用方中途 `close()` 也不会把 handle 从工作线程底下抽走。
      `AsyncSession(max_clients=)` 的线程池只作为无法走 job 的路径（流式、
      重试循环、逐请求重建句柄）的兜底。
- [x] `perk=`：引擎 ABI 4 本来就能解析，之前是 Python 层误报「引擎没有解析器」，
      现已接上（句柄级与逐请求都可用）。
- [x] `curl_options=`：不再「接受无效果」，按 curl 数值下发；句柄级与逐请求都可用。
- [x] `debug=True`：引擎的 trace 按 curl_cffi 的前缀写到 stderr。
- [x] `curl_infos=`：按 CURLINFO 码（成员或名字）取回，填进 `Response.infos`。
- [x] `cache=`：会话级缓存，重复 GET 命中时 `Response.cached` 为 True。
- [x] `dns=` / `doh_url=`：句柄级与逐请求（引擎为后者派生客户端）。
- [x] `Response.history`：改由引擎逐响应切片的 `history` 提供
      （引擎侧原来只在 `rci_request` 装了记录型 follow 策略，
      `rci_request_with_options` 根本没装，已补齐）。
- [x] `impersonate="name"`：逐请求走引擎的 `impersonate` 选项，
      不再重建 handle（`name:no` 的「不发预设默认头」也修好了）。
- [x] `cookies=` 传 `CookieJar` 时按目标 URL 过滤域/路径/secure，
      不再把别的域的 cookie 发出去。
- [x] `data=` 接受 `BytesIO`（curl_cffi 的同一形状）。

## 已补齐：`stream=True` 现在是活读

- [x] **`iter_content` 边到边迭代**：`stream=True` 把传输放到自己的线程，
      head 立刻返回，`iter_content(n)` 在 body 到达时按片产出
      （`requests_core/_stream_reader.py`）。`content` / `text` 仍是普通属性
      （与 curl_cffi 同形），首次读取时收齐剩余 body；中途 `close()` 中止传输
      并让 `content` 抛 `StreamConsumedError`，不会回一段截断的 body；
      `max_filesize` 在超限那一刻中止（由 chunk 回调返回中止码，而不是让
      异常穿出 ctypes 回调被打印忽略）；上限在**传输线程启动之前**就装进 reader
      （否则快服务器可能整包收完才轮到判断，本地回环上 30 次里漏 6 次），
      且请求级为 None 时用 `Session(max_filesize=…)`。会话 `close()` 会先停掉
      未读完的流，不会在传输线程还活着时释放 handle；`terminate` 标志在
      每次中止后都清掉，否则下一个请求会报 "terminated"。

## 层 4：明确不做（附原因）

- [~] `Response.history`：curl_cffi 自己的 `history` 恒为空列表
      （`_parse_response` 里是 `TODO: history urls`）；本包填真实 hop，属于超出对齐。
- [x] `thread="gevent"/"eventlet"`：与 curl_cffi 同语义——请求交给那个库的
      协作式线程池执行（`gevent.get_hub().threadpool.spawn(...).get()` /
      `eventlet.tpool.execute`），调用方 greenlet 不再被阻塞。库没装时退回普通
      调用并发 warning。
- [x] `http_version="v3"` 的「h3 失败后回落 h2/h1」：引擎的 `http3` 请求选项
      新增 `fallback`（`v3` 传 true，`v3only` 传 false）。QUIC 连不上时 `v3`
      走普通 HTTP/1.1-或-2 路径，与 curl 的 `CURL_HTTP_VERSION_V3` 一致。
- [~] `rci_request_upload`（流式读回调上传）：引擎有这条 ABI，但 curl_cffi 0.15
      没有流式上传参数（`data=` 的类型只到 `BytesIO`，一次性读全量；`content=`
      不存在），所以没有 Python 用法可对齐。`api_audit.py` 把它记作 INTERNAL
      并写明原因，而不是假装有路由。

## 实例 / 类属性面

- [x] `Response.request`：引擎返回实际发送的请求，包成 curl_cffi 的 `Request`
      （`url`/`headers`/`method`/`body`，构造参数全必填，同名同序）。
- [x] `Session` 暴露 `cert`/`extra_fp`/`interface`/`http_version` 四个构造属性，
      且构造后赋值会重建 handle 生效（`http_version="v1"` 立即强制 HTTP/1.1）。
- 剩余差异只在私有属性（`_closed`、`_thread`、`queue`、`stream_task` 等），
  没有对等语义。

## 已补齐：`http_version` 的 h2 系列

- [x] `v2` / `v2tls` / `v2_prior_knowledge` 之前被静默丢成 HTTP/1.1（只接了
      `http1_only`）。现在按引擎的请求级 `http_version` 开关下发（`2.0` /
      `2tls` / `2_prior_knowledge`），明文 URL 上 `v2tls` 会明确报错而不是降级。
      唯一的引擎限制：不支持 `Connection: Upgrade` 式的 h2c 协商（curl_cffi 在
      明文 http 上会发 `Upgrade: h2c`），引擎只有 h2c prior-knowledge。

## 超集（比 curl_cffi 宽，不追求逐字一致）

- `iter_content` / `iter_lines` 在**非流式**响应上也工作（对已收齐的 body 切片）；
  curl_cffi 在非流式响应上直接 `assert self.queue` 抛 AssertionError。
  `decode_unicode=True` 我们也支持；curl_cffi 抛 NotImplementedError。
  这两处是本包多给的功能，不会让 curl_cffi 的代码出问题（它们本来就会崩）。
- `raise_for_status` 抛 `HTTPStatusError`（`HTTPError` 的子类，消息相同）；
  `except curl_cffi.HTTPError` 能接住。
- 同时导出 `multipart=CurlMime` 与 `files=`（curl_cffi 的 `files=` 直接
  NotImplementedError）。

## ABI 5 数据面（2026-12-04，契约 39 函数）

- [x] **`session.cookies` 的变更同步到引擎 jar**（`rci_client_set_cookie` /
      `rci_client_delete_cookies`）。之前 `session.cookies.delete("sid")` 只改
      Python 副本，引擎 jar 仍留着，`session.cookie_jar()` 会列出、且下次响应可能
      回流。现由 `Cookies._on_change` 钩子镜像到引擎。
- [x] **WebSocket 的帧类型与关闭码真正上线**（`rci_websocket_send_kind` /
      `rci_websocket_close_with`）。`send(flags=PING)` 现在是 ping 帧而不是二进制帧，
      `close(code, reason)` 的码与原因真的发给对端。
- [~] `rci_websocket_open_with_callbacks` / `rci_websocket_run`：引擎有个 Rust 事件
      循环版（回调期间 socket 放回槽位，**回调里 `ws.send(...)` 是真支持的**，
      不持有锁）。仍不接的唯一实质理由：**Python 回调抛的异常穿不进 Rust**
      （ctypes 吞掉，既不触发 on_error 也不停循环），而本包 `run_forever` 的
      同步循环里回调异常会正常传播给调用者——接过来反而是行为退化。
      要 Rust 感知，得新增一条「回调返回 int 表示继续/停止」的 ABI（append-only）。
- [~] `rci_http3_stream`：HTTP/3 流式单发；`http3_get` 已覆盖一次交换。

## 线上指纹对齐（2026-12-04，tls.peet.ws 实测）

对同一 profile（chrome146 / chrome136 / chrome150）同时跑两边，比较服务端回显：

- [x] **HTTP/2 `akamai_fingerprint` 逐字相同**，`akamai_fingerprint_hash` 相同
      （修复引擎两处：WINDOW_UPDATE 少 65535；Chrome 系预设缺伪头顺序 `m,a,s,p`）
- [x] JA4 相同（现代反爬主要看 JA4）
- [~] 老版本 Chrome（chrome100/104/110、edge99 等）的 `padding` 扩展：curl 有、我们没有
      （JA4 前缀 t13d1516 与 t13d1515 之差）。BoringSSL 只在 ClientHello 256–511
      字节时补 padding，libcurl 无条件补；强补只会让扩展数对上而体积仍差约 1KB。
      已与引擎并行会话确认，属 libcurl vs wreq+BoringSSL 的布局差，非 profile 缺字段。
- [~] JA3 不同：Chrome 的 `permute_extensions(true)` 每次握手随机置换扩展顺序
      （真实 Chrome 也这样做，libcurl-impersonate 不置换），所以 JA3 拼接哈希
      必然不同。这是**更真实**而非缺陷。
- [~] TLS GREASE 值（`0xbaba`/`0x5a5a` 等）与 ECH `config_id` 每次随机，
      结构一致。属预期。

## 产品定位差异（不是缺陷，显式记录）

- `impersonate` 的默认值：curl_cffi 默认 `None`（用 libcurl 自己的 ClientHello 和
  最少请求头）；本包默认 `chrome150`（这是本包的卖点：不发请求也像浏览器）。因此
  同一请求两边发出的头集合不同，`download_size` 等计数也就不同（服务端回显）。
  显式 `impersonate="chrome150"` 时两边一致。要在本包复现 curl_cffi 的最小头，
  用 `default_headers=False`。

## 验证

```bash
python3 -m pytest -q          # 370 passed / 79 skipped（联网用例默认跳过）
python3 scripts/api_audit.py  # ABI 函数 / Python 公开面逐项对照，verdict: ALIGNED
```

`tests/test_gap_closure.py` 是这轮行为的清单：每条测试名就是它守的那个差距。
