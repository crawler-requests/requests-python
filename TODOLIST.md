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
- [x] 子模块：`session` `cookies` `headers` `models` `utils` `exceptions`
      `errors` `websockets` `impersonate`
- [x] `NOT_SET` 哨兵（`requests_core.NOT_SET` 与 `.utils.NOT_SET` 同一个）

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

## 层 3：本轮已完成

- [x] `session.curl_infos`：每次响应后追加 `{url, status, headers}`，保留最近 64 条
- [x] `Response.encoding` 的自动探测：explicit → charset → `default_encoding`
      （字符串或 callable）
- [x] `Session.retry` 接受 `RetryStrategy` 对象（count/delay/jitter/backoff）
- [x] `Session.proxies` 的 `dict` 按目标 scheme 选择；`all` 优先
- [x] `Response.history` 每项带 `headers`（引擎只给 status+url，这里补 `{}` 占位并记录）
- [x] `curl_infos` 每次响应后追加；`curl_options` 无 ABI 透传口，已改为显式警告
- [x] `perk=`：明确抛 `ValueError`（引擎无 PERK 解析器，已记录原因）
- [ ] 真正的异步（引擎 ABI 同步阻塞；当前为线程池，需要 ABI 提供非阻塞调用）

## 层 4：仅剩的、需要动引擎 ABI 的项

- [ ] 真异步（`curl_multi` 等价物）：当前 ABI 是同步阻塞契约，Python 侧用线程池
- [ ] 流式逐块回调已由 ABI 3 提供；如需 `iter_content` 真正边收边用，需要把
      `Response` 的数据源改成回调迭代（API 形状会破坏 curl_cffi 兼容）
