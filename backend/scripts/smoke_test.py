"""端到端接口校验：导出、AI 问数（UTF-8）、权限边界。

使用方式：先在 backend 目录启动服务（uvicorn app.main:app --port 8000），再单独运行本脚本。
脚本只依赖标准库 urllib，便于在未安装测试框架的机器上快速冒烟。
它以 X-Role 请求头切换演示角色（仅 dev/test 环境生效），因此不要用于验证真实鉴权链路。
输出以“可读的核对信息”为主（状态码/字节数/行数/是否可回答），不做断言，便于人工比对。
"""

import json
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"


def call(path, role="exec", method="GET", body=None):
    url = f"{BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("X-Role", role)
    if data:
        request.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
            # 保留原始 headers 对象，便于大小写不敏感取值
            headers = response.headers
            if raw[:1] in (b"{", b"["):
                try:
                    return response.status, json.loads(raw.decode("utf-8")), headers, raw
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return response.status, None, headers, raw
            return response.status, None, headers, raw
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "ignore"), {}, b""


print("== 页面导出 ==")
for page in ["overview", "sales", "items", "members", "delivery", "marketing"]:
    status, payload, headers, raw = call(f"/exports/page?page={page}&file_format=csv&period=month")
    disposition = headers.get("Content-Disposition", "") if headers else ""
    print(
        f"{page}: status={status} bytes={len(raw)} "
        f"rows={headers.get('X-Export-Rows') if headers else None} "
        f"cd_ok={'filename*=' in disposition}"
    )

print("\n== Excel 导出 ==")
status, payload, headers, raw = call("/exports/page?page=overview&file_format=xlsx&period=month")
print("xlsx:", status, len(raw), "bytes, magic=", raw[:2])

print("\n== AI 问数 ==")
questions = [
    "上月哪些店实收下滑，客流和人均各变了多少？",
    "本期外卖各平台表现如何？",
    "毛利率和扣费后贡献率是多少？",
    "本期差评主要集中在哪些主题？",
    "预算完成率和缺口情况",
    "今天天气怎么样",
]
for question in questions:
    status, payload, _, _ = call(f"/ai/ask?period=month", role="exec", method="POST", body={"question": question})
    data = (payload or {}).get("data", {})
    rows = (data.get("table") or {}).get("rows") or []
    print(f"- {question[:18]}… status={status} answerable={data.get('answerable')} rows={len(rows)}")

print("\n== 权限边界 ==")
status, payload, _, _ = call("/details/key_account?period=month", role="exec")
print("exec 重点账户明细:", status)
status, payload, _, _ = call("/details/key_account?period=month", role="mkt")
print("mkt 重点账户明细:", status, "rows=", (payload or {}).get("data", {}).get("total"))

print("\n== 门店店长范围 ==")
status, payload, _, _ = call("/overview?period=month", role="store")
data = (payload or {}).get("data", {})
print("store scope:", data.get("meta", {}).get("scope"))
print("store delivery kpi 毛利率:", data.get("kpi", [{}])[0].get("value") if data.get("kpi") else None)
