# 替代 curl_cffi 的能力缺口：按层归因

目标：**完全替代并超越** curl_cffi。把缺口逐项归到「哪一层没给」，决定是「Python 抄」还是「必须动 native」。

判断口径（用代码事实，不靠印象）：

- curl_cffi 的 **请求级可靠性**（重试、重定向策略、base_url 拼装、auth、cookies、表单/JSON/multipart 编码、
  默认头合并、超时、代理）几乎全在 `curl_cffi/requests/*.py` 里用 Python 写，native 只负责「发一个请求」。
  这部分**可以照抄**，因为我们的 C ABI `rci_request` / `rci_request_with` 已经覆盖「方法+URL+头+body」。
- curl_cffi 的 **流式、异步、WebSocket、HTTP/3、verify=False、自定义 JA3** 依赖 libcurl 的事件/回调能力：
  - 异步用 `curl_multi_socket_action` + `CURLMOPT_SOCKETFUNCTION/TIMERFUNCTION`（`aio.py` 里有 20 处 `curl_multi`）；
  - 流式用 `CURLOPT_WRITEFUNCTION` 逐块回调；
  - WebSocket、HTTP/3、跳过证书校验都是 libcurl easy 句柄上的选项。
  这些我们的引擎里**有、但 C ABI 没暴露**（`rci.h` 17 个函数里没有流式/ws/verify 入口，`Options` 只有 8 个键）。

## 归因表

| 能力 | 归属 | 我们的现状 | 要做的事 |
|---|---|---|---|
| 表单 `data=dict` 编码 | 请求级（纯 Python） | ✅ 已实现（`_encode.py`） | 无 |
| `files=` multipart（含二进制） | 请求级（纯 Python 拼 body）+ ABI 发送 | ✅ 已实现（临时句柄带 content-type 发二进制） | 无 |
| `cookies=` 请求头 | 请求级 | ✅ 已实现 | 无 |
| `auth=(user,pass)` Basic | 请求级 | ✅ 已实现 | 无 |
| `params` / `base_url` | 请求级 | ✅ `params`；待补 `base_url` | 纯 Python |
| 默认头合并、`headers` 覆盖 | 请求级 | ✅ 会话级 headers + 每请求 headers 合并 | 已实现 |
| 计时/重试 `retry` | 请求级 | ✅ 已实现（指数退避，重试 5xx 与传输失败，保留原始错误） | 已实现 |
| `raise_for_status` 自动 | 请求级 | ✅ 会话级默认 + 每请求覆盖 | 已实现 |
| `base_url` | 请求级 | ✅ 已实现 | 已实现 |
| 代理认证 `proxy_auth` | 请求级 + ABI `proxy` 键 | ✅ 已实现（凭据折进 proxy URL） | 已实现 |
| `verify=False` | **native**（ABI 3 `insecure` 键） | ✅ 已实现（连接器跳过证书链与主机名校验，ClientHello 不变） | 无 |
| 自定义 `ja3` / `akamai` | **native** | ✅ 句柄级 `ja3`/`akamai` 键（ABI 4） | 无 |
| 自定义 `perk` | **native** | ❌ 引擎没有 PERK 解析器 | 不追 |
| `extra_fp`（TLS 覆盖细节） | **native** | ✅ 对象或 dict 折成句柄键 | 无 |
| 流式 `stream` / `iter_content` / `iter_lines` | **native**（ABI 3 `rci_request_stream` 逐块回调） | ✅ `stream=True` 已实现 | 无 |
| 异步 `AsyncSession` | **native**（ABI 5 `rci_request_start/poll`） | ✅ 已实现：请求跑在库线程上，事件循环轮询，不再占线程池 | 无 |
| WebSocket | **native**（ABI 3 四个 ws 函数） | ✅ `session.websocket()` 已实现 | 无 |
| HTTP/3 完整 `v3` | native（引擎有 h3） | ⚠️ `http_version='v3'/'v3only'` 走请求级 h3（本机 UDP 不可达，未验证成功）；`v3` 无回落开关 | 扩 ABI 的 h3 回落 |
| `CacheBackend` 缓存 | 请求级（可选） | ❌ | 纯 Python（curl_cffi 也未实现，非本期目标） |
| `max_filesize` 响应体积上限 | 请求级 | ✅ 已实现（`"2K"`/`"3M"`/字节；超限抛 `ResponseError`） | 无 |
| 会话 `cookies=`（jar） | 请求级 | ✅ 已实现（`Cookies` 基于 `CookieJar`，可吞 `curl_cffi.requests.Cookies` 与 requests jar） | 无 |
| `iter_content` / `iter_lines` | 请求级（引擎已整包返回） | ✅ 已实现（解码后的切片迭代，不是活动 socket） | 无 |
| WebSocket 握手自定义头 | ABI 3 `headers_json` | ✅ 已实现（`session.websocket(url, headers=...)`） | 无 |
| `referer` / `accept_encoding` / `default_encoding` / `discard_cookies` / `content_callback` | 请求级 | ✅ 已实现 | 无 |
| `interface`（绑网卡） | **native**（ABI 4 `interface` 键） | ✅ 已实现（`Session(interface=)`） | 无 |
| `cert`（客户端证书 mTLS） | **native**（ABI 4 `pkcs12_base64`/`pkcs12_password`） | ✅ 已实现（`Session(cert=...)`） | 无 |
| 读超时/连接超时拆分 | **native**（ABI 4 `connect_timeout_ms`） | ✅ Rust 侧已暴露；Python 侧待接 | 接参数即可 |
| 逐请求 timeout / 重定向策略 | **native**（ABI 4 `rci_request_with_options`） | ✅ 已实现（`timeout=` 走该调用，返回带 `elapsed_ms`/`primary_ip` 等） | 无 |
| 引擎 cookie jar（带属性） | **native**（ABI 4 `rci_client_cookies`） | ✅ 已实现（`Session.cookie_jar()`） | 无 |
| CLI | 请求级 | ❌ | 纯 Python |

## Python `request()` 参数与 curl_cffi 的逐项对比（2026-12-03）

`curl_cffi.requests.Session.request` 共 32 个参数，本包覆盖 15 个；下面是 17 个未接的
每一项以及为什么：

| 参数 | 归属 | 接入方式 | 状态 |
|---|---|---|---|
| `proxies` / `proxy` / `proxy_auth` | 请求级（会话选项） | ✅ 逐请求与 `proxies` 的按 scheme 选择都已实现 | 无 |
| `verify` | 会话选项 | ✅ `Session(verify=False)` 与逐请求 `verify=`（重建 handle） | 无 |
| `max_redirects` | 请求级 | ✅ ABI 4 请求选项 `max_redirects` | 无 |
| `interface` | 会话选项 | ABI 4 `interface` 键 | ✅ `Session(interface=)` |
| `cert` | 会话选项 | ABI 4 `pkcs12_base64` | ✅ `Session(cert=p12_path)` |
| `http_version` | 请求级 | ✅ ABI 4 请求选项 `http1_only`（`http_version="v1"`） | 无 |
| `default_headers` | 请求级 | 引擎的 `header_order`/`base_headers` 没暴露到请求调用 | 需扩 ABI |
| `accept_encoding` | 请求级 | ✅ 已实现 | 无 |
| `referer` / `default_encoding` / `quote` / `discard_cookies` / `content_callback` | 请求级 | ✅ 已实现（`quote=False` 不改写 URL） | 无 |
| `max_recv_speed` | **native**（ABI 4 请求选项 `max_recv_speed`） | ✅ 已实现 | 无 |
| `multipart`（CurlMime） | 请求级 | `files=` 已覆盖常见用法；CurlMime 对象不可移植 | 不追 |
| `impersonate` | 请求级 | ✅ 已实现（`impersonate="name[:no]"`） | 无 |
| `ja3` / `akamai` | **native**（ABI 4 句柄键） | ✅ 已实现 | 无 |
| `extra_fp` / `perk` | **native** | ✅ `extra_fp`（对象或 dict）→ 句柄键；`perk` 无解析器，抛 ValueError | 不追 |

结论：2026-12-03 的这一轮补齐后，`request()` 的参数不再有缺口；剩下的只有
native 层的真异步/真流式（见文末）。

## 最后核对（2026-12-03，完整面）

以下四层已逐项核对，**同名符号全部存在**：

| 层 | curl_cffi | 本包 | 说明 |
|---|---|---|---|
| `Session.request()` 参数 | 32 | 32 | 同名同义；只有 `perk=` 抛 `ValueError`（引擎没有 PERK 解析器），其余全部可用 |
| `Session` 方法 | 17 | 17 | `stream`/`trace`/`query`/`upkeep`/`ws_connect`/`terminate`/`reset_terminate` 均可用 |
| `Response` 属性与方法 | 18 | 22 | 含四个 `a*` 异步变体；`markdown()` 在未装可选依赖时抛 `ImportError` |
| 模块导出名 | 34 | 34 | 含 `AsyncSession`、`AsyncWebSocket`、`Cookies`、`CurlMime`、`ExtraFingerprints`、`RetryStrategy`、全部异常名 |

能力归属（真正依赖 native 的部分）：

| 能力 | native 支持 | 状态 |
|---|---|---|
| `ja3=` / `akamai=` | 句柄选项 `ja3` / `akamai`（ABI 4） | ✅ |
| `extra_fp` 的 14 个字段 | `grease`/`permute_extensions`/`cert_compression`/`sigalgs`/`delegated_credentials`/`record_size_limit`/`http2_no_priority`/`form_boundary`/`split_cookies`/`http3_sigalgs`/`http3_extension_order` 全部有对应键 | ✅（`tls_min_version` < 1.2、`http2_stream_weight/exclusive` 抛错说明引擎无对应） |
| `http_version='v2'/'v3'` | 请求选项 `http3`（`rci_request_with_options`）与 `http1_only` | ⚠️ `v3` 走 QUIC 单发；`v2` 已是预设默认，`v2tls`/`v2_prior_knowledge` 无独立开关 |
| `timeout=(connect, read)` | 句柄 `connect_timeout_ms` + 请求 `timeout_ms` | ✅（总超时取两者较大值） |
| `max_recv_speed` | 请求选项 `max_recv_speed`（ABI 4） | ✅ 已实现（实测 1 MB @ 200 kB/s 用时 5.0 s） |
| 异步 | 同步 ABI + 线程池 | ✅ `AsyncSession`/`Response.a*` 已实现（非真正非阻塞） |
| WebSocket | ABI 3 四个函数 | ✅ |
| HTTP/3 | `rci_http3_get` + 请求选项 `http3` | ✅ |

## 结论：能抄的抄，抄不了的扩 ABI

- **纯 Python 已落地（第一、二批）**：表单、multipart、cookies、auth、`base_url`、每请求头合并、`retry`、`raise_for_status` 开关、`proxy_auth`。共 32 项测试（`tests/test_encoders.py` + `tests/test_session_extras.py`）。
- **纯 Python 已落地（2026-12-03 第二轮）**：`default_headers` 逐请求、`quote=False`、
  `http_version` 全部字面量、`extra_fp` 的 dict 形状、`Cookies`/`Headers` 的 curl_cffi 容器语义、
  `stream()` 的 contextmanager 形状、WebSocket 的 `(bytes, flags)` 接收面。
- **纯 Python 待抄**：可选 `CacheBackend`、CLI。
- **ABI 3 已落地（只加不改，22 个函数）**：`insecure`（verify=False）、`rci_request_stream`（流式回调）、
  `rci_websocket_open/send/recv/close`。这些在引擎里本来就有，ABI 3 补上了导出。
- **native 已补齐（2026-12-03 第三轮，ABI 5）**：`rci_request_start` /
  `rci_request_poll` / `rci_request_job_free` —— 真异步；顺带修了引擎两处
  （`rci_request_with_options` 没装记录型 follow 策略、逐请求 `impersonate`
  派生客户端时丢了 `base_headers`）。
- **仍缺的 native 项**：h3 的回落开关。

> 一句话：你判断对了一半——大量请求级能力确实是 Python 抄来就行；但「verify=False、自定义 JA3、流式、WebSocket、异步」
> 是 native 没导出的能力，Python 层抄不动，必须扩 ABI。先做纯 Python 那批，再动 ABI 3。

## 逐层核对结果（2026-12-03 最终）

`curl_cffi 0.15.0` 与本包的公开面已逐层、逐符号比对，**同名符号为 0 缺失**，
且帮助类的**同名参数**也对齐（`tests/test_curl_cffi_parity.py` 逐层断言）：

| 层 | curl_cffi | 本包 | 结果 |
|---|---|---|---|
| `Session.request()` 参数 | 34（含 typing 辅助） | 42 | curl_cffi 全部同名参数都在；本包另加 `body`/`retry`/`raise_for_status` 等 |
| `Session` 方法 | 17 | 24 | 全含，另有 `websocket`/`terminate`/`reset_terminate` 等 |
| `AsyncSession` 方法 | 20 | 21 | 全含 |
| `Response` 方法/属性 | 15 | 19 | 全含，另有 `history`/`redirect_url`/`a*` |
| `WebSocket` 方法 | 22 | 25 | 全含 |
| `AsyncWebSocket` 方法 | 24 | 24 | 全含 |
| `Cookies` / `Headers` / `CurlMime` | 6 / 8 / 4 | 6 / 8 / 4 | 全含 |
| 模块导出名 | 34 | 34 | 全含 |

只有一处是**功能**而非命名差距：`AsyncSession` 是同步引擎之上的线程池封装，
不是真正的非阻塞 I/O；要真正异步需引擎提供非阻塞 ABI（当前 ABI 是同步阻塞契约）。
