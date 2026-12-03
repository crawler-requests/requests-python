# curl_cffi 对齐 todolist

逐项记录「已对齐 / 待对齐」，每条都附验证方式。以 `curl_cffi 0.15.0` 实测为基准。

## 层 1：符号与签名（已全部对齐）

- [x] `Session.request()` 32/32 参数名 + 默认值
- [x] `Session` 17/17 方法
- [x] `AsyncSession` 20/20
- [x] `Response` 15/15（+ 我们的 info/show/save）
- [x] `WebSocket` 22/22、`AsyncWebSocket` 24/24
- [x] `Cookies` / `Headers` / `CurlMime` 方法名 + 参数名
- [x] 模块导出名 34/34
- [x] 异常类全套 + 继承关系 + `.code`

验证：`tests/test_curl_cffi_parity.py`

## 层 2：语义 / 行为（本轮补齐）

- [x] `allow_redirects=None` 走会话策略；`False` 在临时 handle 路径也生效
- [x] `params` 保留重复键（`a=1&a=2`），会话 params 与逐请求合并
- [x] 会话属性可修改并对后续请求生效：`headers` `auth` `params`
      `verify` `timeout` `proxies` `impersonate` `allow_redirects`
      `max_redirects` `default_headers` `default_encoding`
- [x] `proxies` 接受 curl_cffi 的 `all` 键
- [x] `sess.verify=False` / `sess.impersonate=...` 会重建 handle（ABI 每 handle 固定）
- [x] `stream()` 同时支持 `with` 与迭代
- [x] `verify="ca.pem"`、`REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE`
- [x] `trust_env` 与 `no_system_proxy`（引擎新增键）
- [x] 错误分类（DNS/TLS/超时/重定向/协议）+ `advice()`
- [x] 参数前置校验（header/timeout/auth/json/URL）

## 层 3：仍待对齐

- [ ] `session.curl_infos`：curl_cffi 会在响应后填入 `{url, status, headers}`；
      我们只存列表未填充
- [ ] `Response.encoding` 的自动探测：curl_cffi 在没 charset 时用
      `default_encoding` callable；我们只在显式编码时
- [ ] `Session.retry` 接受 `RetryStrategy` 对象（curl_cffi 的 `delay/jitter/backoff`），
      我们只接受 int
- [ ] `Session.proxies` 的 `dict` 形式按目标 scheme 选择（`all` 优先级已支持，
      `{http:..., https:...}` 需按 URL 选）
- [ ] `Response.history` 每项应带 `headers`（引擎只给 status+url）
- [ ] `Session.curl_options` / `curl_infos` 的实际行为（curl 原生 opt 透传）
- [ ] `perk=`：引擎无 PERK 解析器（明确不支持，已记录原因）
- [ ] 真正的异步（引擎 ABI 同步阻塞；当前为线程池）
