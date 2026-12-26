# csvlens

在仓库根目录运行，无需安装第三方包。`csvlens` 只读输入文件，将结果写到标准输出。
以下命令在 Python 3.12.3 上用随附的 `sample_people.csv` 验证过。

```text
python3 -m csvlens FILE [head | cols | stats | filter '表达式'] [选项]
```

## 实测示例

**1. 预览。** 省略子命令等同于 `head`，默认最多 10 行。样例的 6 行全部显示。

```sh
python3 -m csvlens sample_people.csv
```

**2. 找年龄最大的两人。** 先对所有行排序，再取前两行：Bo（42）、Yan（36）。

```sh
python3 -m csvlens sample_people.csv head --sort age:desc --limit 2
```

**3. 查看列名和推断类型。** 依次为 `name str`、`age int`、`city str`、
`score float`、`joined date`、`active bool`。

```sh
python3 -m csvlens sample_people.csv cols
```

**4. 统计所有列。** `age` 有 5 个非空值、1 个空值，范围为 28 到 42，
均值和中位数都是 34。`city` 中 Beijing 和 Shanghai 并列第一，各出现 2 次。

```sh
python3 -m csvlens sample_people.csv stats
```

**5. 导出均值最高的列。** JSON 数组仅含 `score` 一项，`mean` 为 85.0，
`median` 为 88.5，`top` 的第一项是 `{"value": 88.5, "count": 2}`。

```sh
python3 -m csvlens sample_people.csv stats --sort mean:desc --limit 1 --format json
```

**6. 组合两个条件。** 结果为 Lin 和 Bo。用外层单引号保护整个表达式，
避免 shell 把 `>` 或 `<` 当作重定向。

```sh
python3 -m csvlens sample_people.csv filter 'age>30 and city==Beijing'
```

**7. 匹配子串。** 输出 CSV 表头和两条 Shanghai 记录：Mei、Yan。

```sh
python3 -m csvlens sample_people.csv filter 'city contains "hai"' --format csv
```

**8. 匹配列表。** `"Portland, OR"` 内的逗号属于地名。按名字排序得到 An、Bo、Lin。

```sh
python3 -m csvlens sample_people.csv filter 'city in (Beijing,"Portland, OR")' --sort name
```

**9. 比较日期和布尔值。** 结果依次为 Bo（2023-06-14）、Yan（2024-09-23）。

```sh
python3 -m csvlens sample_people.csv filter 'joined<2025-01-01 and active==true' --sort joined --format csv
```

**10. 查询空值。** 只返回 Kai，JSON 中 `age` 是 `null`，`active` 是 `false`。

```sh
python3 -m csvlens sample_people.csv filter 'age==null' --format json
```

**11. 没有匹配项。** 退出码仍为 0，CSV 只包含 `name,age,city,score,joined,active` 表头。

```sh
python3 -m csvlens sample_people.csv filter 'age>99' --format csv
```

**12. 过滤、排序、截取。** Lin 和 Bo 同为 88.5 分，保留原先的相对顺序。

```sh
python3 -m csvlens sample_people.csv filter 'active==true' --sort score:desc --limit 2
```

## 输入与类型

- 输入是带表头的 UTF-8 文件，可含 BOM。支持双引号包裹的字段、字段内换行和 `""` 转义。
  忽略空行；去掉表头两侧空白后，列名必须非空且唯一。数据行的字段数必须与表头一致。
- 默认在前 8192 个字符中试读逗号、分号和制表符，比较各行字段数与表头的一致性、
  残留引号数和表头宽度。完全平局时按逗号、分号、制表符的顺序选择。若两种解释都成立，
  可用 `--delimiter comma`、`--delimiter semicolon` 或 `--delimiter tab` 指定输入分隔符。
- 空字段、纯空白以及 `NA`、`N/A`、`NaN`、`None`、`null` 均为空值，不区分大小写。
  数字 `0` 和布尔值 `false` 不是空值。
- 用整列非空值依次尝试 `int`、`float`（包括科学计数法）、`date`（有效的 `YYYY-MM-DD`）、
  `bool`（`true/false` 或 `yes/no`，不区分大小写）。不兼容的混合列及全空列为 `str`。
  全是 `0` 和 `1` 的列按整数处理。为了推断类型和排序，程序将文件载入内存，`--limit` 不限制读取量。

## 过滤语法

条件写成 `列名 运算符 值`，用 `and` 连接。列名和字符串匹配区分大小写，关键字不区分。
包含空格、逗号或括号的列名和字面量需要单引号或双引号，如 `"full name" contains "Li Ming"`。
引号内可用反斜杠转义引号和反斜杠。解析器只识别以下语法，不执行 Python 代码。

- `==`、`!=`、`<`、`<=`、`>`、`>=` 按列类型比较。右侧是字面量，不是另一列的名称。
- `contains` 用于字符串列的子串匹配；`in` 接受非空列表，如 `age in (28,34)` 或 `age in [28,34]`。
- `==null` 和 `!=null` 分别选择空值和非空值。空值可参与相等、不等和列表判断，
  不参与大小比较或子串匹配。`age!=30` 包含空年龄，若要排除它们，可再加 `and age!=null`。

## 统计、排序与输出

- `stats` 每列一行。`count` 是非空数，`nulls` 是空值数，`unique` 是非空去重数。
  `min`、`max` 按列类型比较，`mean`、`median` 只计算数值列。无可用值时返回空值。
  `top` 最多列出三个非空值及其频次，频次相同时先出现的值排在前面。
- `--sort 列名` 或 `--sort 列名:asc` 升序，`:desc` 降序。排序稳定，空值始终在最后。
  `cols` 和 `stats` 按输出字段排序，不支持按列表 `top` 排序。
- `--limit N` 在过滤和排序后取前 N 行，允许 0。除 `head` 外，默认不截取。
  对 `cols` 和 `stats`，限制的是输出的列数，不是参与推断或统计的输入行数。
- `--format table` 是默认格式，空字段和缺失的统计值显示为 `-`，字段内换行显示为 `\n`。
  `--format json` 输出对象数组，保留数字、布尔值和空值类型；日期为 ISO 字符串。
  `--format csv` 使用逗号分隔，`head` 和 `filter` 保留原始字段文本（例如 `0002`），
  `stats` 的 `top` 字段为 JSON 数组。空结果仍保留表头，JSON 则为 `[]`。

## 错误与测试

成功返回 0。读取、CSV 结构、表达式或排序错误返回 1；命令行参数错误返回 2。
例如，下面的命令故意使用不存在的列，标准输出为空，标准错误提示
`csvlens: sample_people.csv: unknown filter column 'ages'`，退出码为 1。

```sh
python3 -m csvlens sample_people.csv filter 'ages>30'
```

在当前目录运行专项测试和完整回归测试：

```sh
TMPDIR="$PWD" python3 -m unittest tests.test_csvlens
TMPDIR="$PWD" python3 -m unittest discover
```
