#!/bin/bash
# <swiftbar.title>AnyRival signups and paying users</swiftbar.title>
# <swiftbar.refreshOnOpen>false</swiftbar.refreshOnOpen>
# Token lives in the macOS keychain:
#   security add-generic-password -U -a "$USER" -s anyrival-widget -w '<STATS_WIDGET_TOKEN>'
TOKEN=$(security find-generic-password -s anyrival-widget -w 2>/dev/null)
if [ -z "$TOKEN" ]; then
  echo "AR ⚠"; echo "---"; echo "钥匙串里没有 anyrival-widget 的 token"; exit 0
fi
# printf is a shell builtin and curl reads the header from stdin, so the token never shows up in `ps`.
BODY=$(printf 'Authorization: Bearer %s\n' "$TOKEN" | curl -s -m 20 -w '\n%{http_code}' -H @- https://www.anyrival.com/api/admin/widget-stats)
CODE=${BODY##*$'\n'}; JSON=${BODY%$'\n'*}
if [ "$CODE" != "200" ]; then
  echo "AR ⚠"; echo "---"; echo "取数失败（HTTP ${CODE:-无响应}）"; echo "刷新 | refresh=true"; exit 0
fi
JSON="$JSON" osascript -l JavaScript <<'JS'
const d = JSON.parse($.NSProcessInfo.processInfo.environment.objectForKey("JSON").js);
const t = s => s ? new Date(s).toLocaleString("zh-CN", {timeZone: "Asia/Shanghai", hour12: false}).slice(0, 16) : "暂无";
[`AR 注册 ${d.signups} · 付费 ${d.paid_users}`, "---",
 `今天新增注册 ${d.signups_today}（近 7 天 ${d.signups_7d}）`,
 `今天新增付费 ${d.paid_today}（近 7 天 ${d.paid_7d}）`,
 `最近一笔付费 ${t(d.last_paid_at)}`,
 `更新于 ${t(d.checked_at)} | color=gray`, "---",
 "打开 AnyRival | href=https://www.anyrival.com/", "刷新 | refresh=true"].join("\n");
JS
