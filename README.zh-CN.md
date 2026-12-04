# requests-python

[English](README.md) | **简体中文**

一个 `requests` 风格的 Python HTTP 客户端，浏览器指纹是真实的：每个请求都会发出所选
Chrome / Firefox / Safari / okhttp 预设的 TLS ClientHello、HTTP/2 SETTINGS 和伪头顺序。
指纹引擎只有一份，用 Rust 实现
（[rust-curl-impersonate](https://github.com/crawler-requests/rust-curl-impersonate)），
以 C ABI 动态库随包发布——没有子进程，不查系统 `libcurl-impersonate`，只走 `ctypes`。

```python
import requests_core as requests

r = requests.get("https://tls.peet.ws/api/all", profile="chrome150")
echo = r.json()
print(r.status_code, r.version_text)   # 200 HTTP/2.0
print(echo["tls"]["ja4"])                 # t13d1516h2_8daaf6152771_d8a2da3f94cd
```

## 为什么还要另一个客户端？

`curl_cffi` 也做浏览器伪装。区别在引擎和打包方式：

| | requests_core | curl_cffi |
|---|---|---|
| 引擎语言 | Rust（`wreq` + BoringSSL） | C（`libcurl-impersonate`） |
| 访问原生代码的方式 | 进程内 `ctypes` 加载每个平台一份动态库 | 进程内 cffi 加载 libcurl |
| 可选指纹 | 48 个 curl-impersonate 预设 **加上**约 290 条从真实浏览器/运行时进程抓取的指纹库记录（Chromium 156–160、Firefox 158–162、Go、Java、Node、curl ……） | curl-impersonate 预设 |
| 新增指纹 | 运行时注册 JSON 记录（`load_fingerprints`），或直接改库 | 重新编译 libcurl |
| 与其它语言打通 | 一份 C ABI（`rci.h`，24 个函数），Java、Go、Node、PHP、C#、Ruby、Dart 绑定都读同一份头文件 | 只有自己的 Python 绑定 |

两者都对能力边界诚实：Rust 引擎的 ClientHello 由 BoringSSL 发出，抓包里有、BoringSSL
发不出的扩展会写进记录的 `deviation`，而不是悄悄丢掉。

## 安装

```bash
pip install .                      # 构建 wheel，内含当前平台的动态库
python3 scripts/embed_native.py    # 仅当 requests_core/native/ 缺失时
```

一个 wheel 只带一个平台的动态库（10–12 MB）；仓库里已 vendored Linux（gnu 与 musl）、
macOS、Windows 的 x86_64 与 aarch64，因此克隆下来在任何平台都能直接用。

要求 Python 3.8+；运行时不依赖 Rust 工具链，也没有其它 Python 依赖。

## API

模块级动词——每次调用开一个短生命周期会话：

```python
requests_core.request(method, url, **kw)
requests_core.get / post / put / patch / delete / head / options(url, **kw)
```

会话——复用连接和 Cookie，并持有会话级默认值：

```python
Session(profile=..., timeout=30, verify=..., proxy=..., proxy_auth=...,
        headers=..., http1=..., follow_safe=..., base_url=..., retry=...,
        raise_for_status=..., cookies=..., max_filesize=..., interface=...,
        cert=..., debug=..., discard_cookies=..., response_class=...,
        thread=..., curl_options=..., curl_infos=...)
```

`ja3="771,4865-...,..."` 用 JA3 字符串（其中的 cipher、曲线与扩展顺序覆盖在
`chrome150` 之上）注册一条指纹记录，并用它发这一次请求；`impersonate="chrome150:no"`
选中一个预设但不带它自己的默认头，对应 curl 的 `--impersonate` 开关。

`interface="enp5s0"` 把出站 socket 绑到指定网卡（curl 的 `CURLOPT_INTERFACE`）；
`cert="client.p12"`（或 `cert=("client.p12", "密码")`）用于 mTLS 客户端证书，对应
curl 的 `CURLOPT_SSLCERT`/`CURLOPT_SSLKEY`。

- **一个线程一个会话。** 每次引擎调用都会阻塞调用线程，句柄不是线程安全的。
- 每个请求支持：`headers`、`body`、`data`（dict/pairs → 表单编码）、`json`、
  `files`（multipart，二进制安全）、`params`、`cookies`、`auth`（Basic）、
  `allow_redirects`、`retry`、`raise_for_status`、`timeout`、`stream`、
  `max_filesize`、`referer`、`accept_encoding`、`default_encoding`、
  `discard_cookies`、`content_callback`、`max_redirects`、`http_version`、
  `proxies`/`proxy`/`proxy_auth`、`verify`、`interface`、`cert`、`impersonate`、
  `ja3`、`default_headers`、`akamai`（句柄级：`settings|window_update|pseudo_order`
  的 h2 形状）、`extra_fp`、`multipart`（`CurlMime`）、`quote`、`base_url`、`http3`。
  curl_cffi 的 32 个参数名全部接受。
  默认跟随重定向；`allow_redirects=False` 在第一个响应处停下，`follow_safe=True`
  还会拒绝跳转到私网地址。
- `Session(verify=False)` 等价于 curl 的 `-k`：不校验证书链和主机名；其余一切（包括
  TLS ClientHello）都不变。
- `session.websocket(url)` 返回一个 `WebSocket`，有 `send_text` / `send_bytes`、
  `recv()`（返回 curl_cffi 的 `(payload, flags)`）、`recv_str()` / `recv_json()`
  和 `close()`；原始帧字典仍可通过 `frames()` 取到。升级请求走同一个模拟客户端，
  因此携带该 profile 的 ClientHello 与预设的 WebSocket 头。
- `stream=True` 是活读：传输跑在独立线程上，响应头立刻可用，`iter_content(n)`
  在 body 到达时逐片产出（可中途 close；`max_filesize` 到上限即中止）。
  `content` / `text` 仍是普通属性，首次读取时收齐剩余 body。
- `profile` 是 `requests_core.profiles()` 里的任意名字：48 个预设
  （`chrome150`、`firefox155`、`safari260`、`okhttp5`、`tor145` ……）加上指纹库记录
  （`chrome160`、`go1.23` ……）。默认 `chrome150`。`profile_info(name)` 返回
  family、platform、fidelity、deviation 以及是否有 HTTP/3。
- `load_fingerprints(document)` 为当前进程注册记录——单条记录、一个列表，或
  `{"fingerprints": [...]}`。
- `http3_get(profile, addr, host, path)` 通过 QUIC 发一个 GET。
- `cookies` 是会话级 Cookie jar（`Session(cookies=...)`，也可以是
  `curl_cffi.requests.Cookies` 或 requests 的 jar）；逐请求的 `cookies=` 会覆盖它。
- `max_filesize` 对应 curl 的同名选项：`"2K"`、`"3M"` 或字节数。超过上限的响应会抛
  `ResponseError`。
- 逐请求的 `timeout` 走 `rci_request_with_options`，因此 `Response` 还会带上
  `elapsed_ms`、`elapsed`、`download_size`、`primary_ip`、`primary_port`。
- `Session.cookie_jar()` 返回引擎的 cookie jar，每个 cookie 带属性（name、value、
  domain、path、secure、http_only、expires）；`Session.handle_options()` 返回句柄的构建设置。
- `Response` 暴露 `status_code`、`http_version`（curl 的版本号，可读形式在
  `version_text`）、`url`、`headers`（大小写不敏感、重复名字保留、`raw` 为字节）、
  `text`、`content`、`json()`、`iter_content()`、`iter_lines()`、
  `raise_for_status()`、`ok`、`cookies`（`Cookies`）、`redirects`、`history`。
  非 UTF-8 响应体通过 `content` 作为字节返回；设编码之前 `text` 会抛错。
- `Cookies` 与 `Headers` 就是 curl_cffi 的容器：`Cookies` 基于 `CookieJar`
  （域名/路径作用域、`get_dict(domain=)`、`__Secure-`/`__Host-` 前缀规则、
  `get` 歧义时抛 `CookieConflict`）；`Headers` 保留重复名字
  （`multi_items()`、`get_list()`、`raw` 为 `[(bytes, bytes)]`）。
- `CurlOpt`、`CurlInfo`、`CurlECode`、`CurlHttpVersion`、`CurlSslVersion`、
  `CurlFollow`、`CurlMOpt` 以 libcurl 的数值导出。
- `http_version="v3"` 在 QUIC 失败时回落到 HTTP/2-或-1.1，`"v3only"` 是严格模式。
- `curl_options={CurlOpt.USERAGENT: ...}`、`debug=True`（trace 打到 stderr）、
  `curl_infos=[CurlInfo.RESPONSE_CODE]`（填充 `Response.infos`）、`cache=`、
  `dns=`、`doh_url=`、`perk=` 都直通引擎；`AsyncSession` 每个请求跑在引擎
  自己的线程上（ABI 5），事件循环不会被阻塞。
- `session.stream(method, url, ...)` 是上下文管理器（`with ... as r:`），与
  curl_cffi 同形；`AsyncSession.stream` 是它的异步版。
- `session.websocket(url)` 返回的 `WebSocket`，`recv()` 返回 curl_cffi 的
  `(payload, flags)`；原始帧字典仍可通过 `socket.frames()` 取到。

表单编码、multipart、Basic auth 和 Cookie 都在 Python 侧组装
（`requests_core/_encode.py`），做法与 curl_cffi 一致，所以不需要更宽的 ABI。

## 命令行

```bash
python -m requests_core https://tls.peet.ws/api/all
python -m requests_core -X POST -H 'Content-Type: application/json' -d '{"a":1}' https://httpbin.org/post
python -m requests_core --json -v https://tls.peet.ws/api/all
python -m requests_core --profiles | head
python -m requests_core --profile-info firefox155
python -m requests_core -k --timeout 5 https://self-signed.badssl.com/
```

同时安装 `requests-core` 控制台脚本。请求失败时退出码为 1，并把具体的错误打到
stderr；`-v` 会打印 HTTP 版本、耗时、对端地址与 body/header 字节数。

## 错误类型

错误是有类型、带 curl 错误码的，与 curl_cffi 一致：

| 情况 | 类 | `.code` |
|---|---|---|
| 连接被拒 / 被重置 | `ConnectionError` | 7 |
| 域名无法解析 | `DNSError` | 6 |
| 超时 | `Timeout` | 28 |
| 证书 / 握手 | `SSLError` | 35 / 60 |
| 重定向次数超限 | `TooManyRedirects` | 47 |
| 只有主机名没有 scheme | `MissingSchema` | 3 |
| 不支持的 scheme | `InvalidSchema` | 1 |
| 被 `Session.terminate()` 中止 | `TerminatedError` | 42 |
| 未知 profile | `ImpersonateError`（会列出最接近的名字） | — |

它们都继承自 `RequestException`，而 `RequestException` 继承自本包最初的
`RciError`，所以已有的 `except RciError` 继续有效。

`requests_core.exceptions.advice(error)` 给出一行修复建议（"raise timeout= 或用
timeout=(connect, read)"），CLI 会在错误后面打印它。证书失败与端口拒绝都报成
"client error (Connect)"，这里用一次同 URL 的 verify=False 重试区分，因此自签证书
抛出的是 `SSLError`（code 60）。

## 顺手的几个小功能

```python
with requests_core.Session() as s:
    s.download("https://example.com/logo.png", "logo.png")   # 取回并落盘
    r = s.get("https://tls.peet.ws/api/all")
    print(r.info())          # 状态/耗时/对端/字节数，一个 dict
    r.show()                 # 打印状态行与 body，返回自身
    r.save("body.json")      # 只落盘
```

`trust_env=True`（默认）会按请求读取 `http_proxy`/`https_proxy`/`all_proxy` 与
`no_proxy`；`trust_env=False` 完全忽略它们。`verify=` 接受 `True`、`False` 或 CA
证书包路径（也会读 `REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE`）。

`params` 支持重复键（`[("a", 1), ("a", 2)]` → `a=1&a=2`），`Session.cookies`
可以放进新的 Session 复用；`set_default_profile("firefox155")` 把模块级动词的默认
profile 换掉。

## 原生库是怎么加载的

各操作系统自己的动态链接器，经标准库调用——不是子进程，也不是外部 CLI：

| 系统 | 文件 | 加载器 |
|---|---|---|
| Linux | `librust_curl_impersonate_ffi.so` | glibc `dlopen` |
| macOS | `librust_curl_impersonate_ffi.dylib` | `dyld` |
| Windows | `rust_curl_impersonate_ffi.dll` | `LoadLibrary` |

`ctypes.CDLL(path)` 调 CPython 的 `_ctypes` 扩展，后者调上述加载器，把库映射进解释器
的地址空间（Linux 上加载后可在 `/proc/self/maps` 里看到）。
`tests/test_requests_core.py` 同时断言加载方式是进程内 `ctypes.CDLL`，且包内不含任何
`subprocess`/exec 调用。

## C ABI 的边界

摆出来，而不是糊弄过去：

- **一个线程一个句柄。** 每次调用都会阻塞。
- **二进制 body 不能配逐请求头。** ABI 有两个请求调用：一个收按长度限定的字节 body
  且不带头，另一个收字符串 body 且带头。封装层会抛 `ValueError`，而不是丢掉其中一边；
  需要 Content-Type 时请设在 `Session` 上。
- **`thread="gevent"/"eventlet"` 真的走那个库的协作式线程池**（与 curl_cffi 同
  语义）；库没装时退回普通调用并 warning。
- **`ja3=` / `akamai=` / `perk=` 都是句柄级设置**（cipher 与曲线列表、h2 SETTINGS
  形状、h3 SETTINGS/伪头顺序/QUIC 传输参数）。`extra_fp` 调整同一句柄的单个字段。

## 按引擎自己的契约逐项实现

引擎发布两份机器可读文件，随库一起 vendored：

- `abi-lock.json`——全部 24 个 `rci_*` 函数的精确 C 签名，以及每个函数进入契约时的 ABI 版本；
- `abi-shapes.json`——每个结构化 JSON 返回值冻结的键集合。

加载时 `requests_core/_contract.py` 用这两份文件校验 ctypes 层：锁里的每个函数都必须
绑定、每个签名必须与锁里的拼写一致（`char *` 与 `const char *` 是所有权规则，所以
算数），每个 JSON 返回必须恰好带上冻结的键。引擎新增而本绑定没绑的函数，会在加载时
报错并点名。`tests/test_contract.py` 还断言每个公开入口都映射到一个锁定函数，因此
Python 公开面不会漂移到 Java、Go、Node、PHP、C#、Ruby、Dart 绑定所读的同一份 ABI 之外。

## 升级 vendored 库

包在 `requests_core/native/MANIFEST.json` 里钉住一个引擎发版（tag、ABI 版本、每个
vendored 文件的 sha256）。

| 任务 | 命令 | 网络 |
|---|---|---|
| 升级到最新发版 | `python3 scripts/embed_native.py` | 从 GitHub release 下载（无需 API token） |
| 升级到指定 tag | `python3 scripts/embed_native.py --tag v0.4.0` | 同上 |
| 从本地 Rust 构建 vendored | `python3 scripts/embed_native.py --from-dir ~/.../rust-curl-impersonate` | 无 |
| 从已下载的压缩包 vendored | `python3 scripts/embed_native.py --from-archives <dir> --tag v0.3.0` | 无 |
| 查看钉住的 tag / ABI | `python3 scripts/native_versions.py status` | 无 |
| CI 门禁：文件未变、宿主 ABI ≥ manifest | `python3 scripts/native_versions.py check` | 无 |

每个压缩包解包前都会对照 release 的 `SHA256SUMS` 校验，最新 tag 从
`/releases/latest` 的重定向里读，不需要 API token。兼容性遵循上游契约：ABI 3 保留
ABI 2 的全部签名、只追加函数，所以本绑定接受任意 `>= 2` 的库；更旧的库会在加载时报错
并附带确切版本号。

## 目录

```
requests_core/
  __init__.py       requests 风格的公开 API、Session、WebSocket、Response
  _ffi.py           ctypes 绑定；签名从随包的 rci.h 解析
  _contract.py      按 abi-lock.json / abi-shapes.json 做运行时校验
  _encode.py        表单、multipart、Basic auth、Cookie 头
  _response.py      Response 对象
  _structures.py    大小写不敏感的 headers
  native/<triple>/  动态库 + rci.h
  native/MANIFEST.json      钉住的 tag、ABI、每个 vendored 文件的 sha256
scripts/embed_native.py     从 release、本地构建或压缩包刷新 native/
scripts/native_versions.py  manifest 刷新 / 校验 / 状态
scripts/api_audit.py        原生函数与 Python 公开面的对齐审计
tests/                      针对本地服务器的离线 pytest 套件
example/                    可运行示例
```

## 开发

```bash
python3 scripts/embed_native.py --target x86_64-unknown-linux-gnu   # 为本机 vendored
python3 -m pytest tests -q                                          # 离线
REQUESTS_CORE_LIVE=1 python3 -m pytest tests -q                     # 另加公网 JA4 校验
python3 scripts/api_audit.py                                        # 公开面对齐
```

## 历史

本仓库最初是 [wangluozhe/requests-go](https://github.com/wangluozhe/requests-go) 的
fork——那是一个基于 Go 引擎的封装。那段 Go 代码已经删掉；现在的代码是在
`requests_core` 和它内嵌的 rust-curl-impersonate 之上的完整重写。

License: MIT。
