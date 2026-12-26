# SubWatch 使用指南

SubWatch 是一个只使用 Python 标准库的本地订阅和免费试用追踪器。它把
下一次扣款、试用结束日期、取消链接和备注放在一个 JSON 文件中，帮助你在
免费试用自动续费之前提醒自己。

运行方式：

```sh
python3 -m subwatch --help
```

下面的例子使用临时目录，不会在当前项目留下 `subwatch.json`：

```sh
demo=$(mktemp -d "${TMPDIR:-/tmp}/subwatch-demo.XXXXXX")
db="$demo/subwatch.json"
trap 'rm -rf "$demo"' EXIT

python3 -m subwatch --db "$db" add "视频会员" \
  --price 12.99 --cycle monthly --next 2027-01-31 \
  --trial-end 2027-01-15 --cancel-url 'https://example.test/cancel' \
  --note '试用结束前检查是否取消' --remind-days 5
python3 -m subwatch --db "$db" add "云存储" \
  --price 9.99 --cycle yearly --next 2027-03-01 --currency USD
python3 -m subwatch --db "$db" list --as-of 2027-01-01
python3 -m subwatch --db "$db" due --as-of 2027-01-01 --within 14
python3 -m subwatch --db "$db" report --json --as-of 2027-01-01
python3 -m subwatch --db "$db" export-ics "$demo/subscriptions.ics" --remind-days 3
```

## 数据库和添加

默认数据库是当前目录的 `./subwatch.json`，也可以用全局选项 `--db PATH`
指定路径。写入采用同目录临时文件、`fsync` 和 rename；如果 JSON 损坏或
结构无效，命令会报错并且不会覆盖原文件。数据库包含稳定的订阅 ID，适合
重复导出 ICS 或 CSV。

```sh
python3 -m subwatch --db "$db" add NAME \
  --price AMOUNT --cycle weekly|monthly|quarterly|yearly \
  --next YYYY-MM-DD [--currency USD] [--trial-end YYYY-MM-DD] \
  [--cancel-url URL] [--note TEXT] [--remind-days N]
```

价格使用 `Decimal` 解析，必须是有限的非负数；`NaN`、无穷大和负数都会
被拒绝。货币是三个英文字母并统一为大写。活动订阅名称按不区分大小写的
完整名称去重；已经取消的旧记录可以保留后再次添加同名活动订阅。

## 查看和到期

```sh
python3 -m subwatch --db "$db" list [--all] [--as-of YYYY-MM-DD]
python3 -m subwatch --db "$db" due [--within N] [--as-of YYYY-MM-DD]
```

`list` 默认只显示活动订阅，按下一次扣款日期排序；`--all` 也显示已经
取消的记录。`days` 是保存的下一次日期与 `as-of` 的日历日差。试用仍未
结束时显示 `TRIAL`。

`due` 默认查看未来 7 天，边界日包含在内；逾期项目无论逾期多久都会出现。
下一次扣款显示 `RENEWS`，试用结束显示 `TRIAL ENDS`，逾期前缀为
`OVERDUE`，当天前缀为 `DUE TODAY`。取消记录永远不出现在 `due` 中。

为了适合 cron 或脚本，`due` 在出现逾期或当天事件时返回 **1**；只有未来
事件或没有项目时返回 **0**。无效参数返回 argparse 的 **2**，数据库、文件
或业务错误返回 **1**。例如：

```sh
python3 -m subwatch --db "$db" due --as-of 2027-01-14 --within 1
status=$?
printf 'due exit=%s\n' "$status"
```

`list`、`due` 和 `report` 都支持 `--json`，可以放在命令前或命令后：

```sh
python3 -m subwatch --db "$db" --json list --as-of 2027-01-01
python3 -m subwatch --db "$db" due --json --within 30
```

## 取消、删除和推进

```sh
python3 -m subwatch --db "$db" cancel NAME [--as-of YYYY-MM-DD]
python3 -m subwatch --db "$db" remove NAME
python3 -m subwatch --db "$db" advance NAME
```

名称匹配是不区分大小写的完整匹配，不是子串匹配。`cancel` 保留记录并
记录取消日期；`remove` 永久删除记录。`advance` 在扣款发生后只把下一次
日期推进一个周期。

月、季、年周期会保存原始锚定日，因此 `2027-01-31` 按月推进到
`2027-02-28` 后，下一次会回到 `2027-03-31`；闰年二月同样支持 29 日。
周周期直接增加 7 天。`list`、`due` 和 `report` 不会自动推进日期；过期的
保存日期会明确显示，避免程序悄悄隐藏漏掉的扣款。

## 报告

```sh
python3 -m subwatch --db "$db" report [--as-of YYYY-MM-DD]
python3 -m subwatch --db "$db" report --json --as-of 2027-01-01
```

报告只统计活动订阅的费用，取消数量和记录仍计入数量统计。每种货币分开
计算，不做汇率转换：每周按每年 52 周换算，每季按每年 4 季换算。月度和
年度合计最后按 0.01、`ROUND_HALF_UP` 舍入。`trials` 是在 `as-of` 当天
或之后结束试用的活动订阅数；`next_charge` 是当天或之后最早的保存扣款
日期，已经逾期的日期不会被冒充为 upcoming charge。

## ICS 日历导出

```sh
python3 -m subwatch --db "$db" export-ics "$demo/subscriptions.ics" \
  --as-of 2027-01-01 --remind-days 3
python3 -m subwatch --db "$db" export-ics "$demo/subscriptions.ics" --force
```

每个活动订阅至少有一个下一次扣款 `VEVENT`；有 `trial-end` 时再有一个
试用结束 `VEVENT`。UID 由订阅 ID 稳定生成，文件使用 CRLF，文本字段会
转义逗号、分号、反斜线和换行。每个事件有显示型 `VALARM`；默认提前天数
是 3，订阅自己的 `--remind-days` 会覆盖导出默认值。

`export-ics` 不会自动修改或过滤保存的过期日期；`--as-of` 用于保持所有
日期型命令接口一致，但日历中的事件仍严格来自数据库保存的下一次扣款和
试用结束日期。已有目标文件必须加 `--force` 才会覆盖。

## CSV 导入导出

```sh
python3 -m subwatch --db "$db" export-csv "$demo/subscriptions.csv"
python3 -m subwatch --db "$demo/imported.json" import-csv "$demo/subscriptions.csv"
```

CSV 导出包含活动和取消记录、稳定 ID、锚定日、备注和提醒天数。导入会把
所有合法行合并到当前数据库；所有行先完整校验，任何缺列、坏价格、坏日期、
重复 ID 或活动名称冲突都会拒绝整个导入，不会部分写入。导出目标已有文件
时也需要 `--force`。

所有数据都只保存在本地 JSON/CSV/ICS 文件中；SubWatch 不联网，也不会进行
支付、取消或汇率操作。
