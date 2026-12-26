# snapvault：本地增量快照

只用 Python 标准库，无需安装依赖。在项目根目录运行 `python3 -m snapvault`。
以下示例在 Linux、Python 3.12.3 上实测。每次备份生成一份完整清单，文件内容按整文件
SHA-256 去重；恢复任意一份快照都不依赖更早的清单。

```text
python3 -m snapvault init REPO
python3 -m snapvault backup SOURCE REPO
python3 -m snapvault list REPO
python3 -m snapvault restore REPO ID|latest DEST [--force]
python3 -m snapvault verify REPO
python3 -m snapvault prune REPO --keep N [--dry-run | --apply]
```

`SOURCE`、`DEST` 分别不能与仓库相同或互相嵌套。建议一个仓库对应一棵源目录，
因为增量统计总是和仓库里最近的一份快照比较。**清理默认只预览，只有 `--apply` 才会删除。**

## 14 个实测示例

按顺序在同一个 shell 中运行。先在当前目录新建独立的演示目录；不要把示例中的
`work`、`src` 或 `repo` 换成真实数据路径。第 7、14 例故意触发错误，预期退出码为 1。

```sh
work=$(mktemp -d ./snapvault-demo.XXXXXX) || exit 1
src="$work/source"
repo="$work/repo"
mkdir -p "$src/sub" "$src/empty" "$src/cache"
printf 'alpha\n' > "$src/note.txt"
printf 'keep\n' > "$src/sub/fixed.txt"
printf 'old\n' > "$src/gone.txt"
printf '*.tmp\ncache/\n' > "$src/.snapignore"
printf 'omit\n' > "$src/sub/x.tmp"
printf 'omit\n' > "$src/cache/item"
ln -s note.txt "$src/shortcut"
```

**1. 初始化仓库。** 可使用新路径或空目录。对有效仓库重复初始化不会清空数据；拒绝接管其他非空目录。

```sh
python3 -m snapvault init "$repo"
```

**2. 首次备份。** 第一行是 `snapshot ID`。本次 `added=3`、`stored_bytes=15`、
`reused_bytes=0`、`skipped_symlinks=1`。忽略的文件和目录不计数。

```sh
python3 -m snapvault backup "$src" "$repo"
```

**3. 原样再备份。** 生成新 ID，但 `unchanged=3 stored_bytes=0 reused_bytes=15`
（只列部分字段），没有再次写入对象。

```sh
python3 -m snapvault backup "$src" "$repo"
```

**4. 修改、删除、新增同内容文件。** `added=1 changed=1 deleted=1 unchanged=1`，
新增、变化、删除分别为 5、5、4 字节。`stored_bytes=5 reused_bytes=10`，因为新增的
`copy.txt` 和 `sub/fixed.txt` 引用同一对象。

```sh
printf 'beta\n' > "$src/note.txt"
rm -- "$src/gone.txt"
cp "$src/sub/fixed.txt" "$src/copy.txt"
python3 -m snapvault backup "$src" "$repo"
```

**5. 列出快照并取最早的 ID。** 从新到旧显示三行，每行都是 `ID files=3 bytes=15`。

```sh
rows=$(python3 -m snapvault list "$repo")
printf '%s\n' "$rows"
first=$(printf '%s\n' "$rows" | tail -n 1 | cut -d ' ' -f 1)
```

**6. 恢复最早的快照。** 输出 `files=3 dirs=2`，读到 `alpha` 和 `old`。空目录仍在，
缓存、临时文件和符号链接不在恢复结果中。

```sh
python3 -m snapvault restore "$repo" "$first" "$work/old"
cat "$work/old/note.txt" "$work/old/gone.txt"
test -d "$work/old/empty" && test ! -e "$work/old/cache"
test ! -e "$work/old/sub/x.tmp" && test ! -L "$work/old/shortcut"
```

**7. 拒绝覆盖非空目录。** 标准错误提示 `destination is not empty (use --force)`，原文件不变。

```sh
python3 -m snapvault restore "$repo" latest "$work/old"
```

**8. 明确合并到已有目录。** `note.txt` 变成 `beta`，快照中没有的 `gone.txt` 仍在。
`--force` 不是镜像同步，不会先清空目标。

```sh
python3 -m snapvault restore "$repo" latest "$work/old" --force
cat "$work/old/note.txt"
test -f "$work/old/gone.txt"
```

**9. 恢复最新快照到新目录。** 此时没有 `gone.txt`，两个内容相同的文件都能单独读取。

```sh
python3 -m snapvault restore "$repo" latest "$work/current"
test ! -e "$work/current/gone.txt"
cmp "$work/current/copy.txt" "$work/current/sub/fixed.txt"
```

**10. 全仓校验。** 输出 `snapshots=3 objects=4 errors=0`。计数是不同对象数，不是文件路径数。

```sh
python3 -m snapvault verify "$repo"
```

**11. 预览只保留最近一份。** `dry-run delete_snapshots=2 delete_objects=2 bytes=10`，
随后逐行列出拟删除的快照 ID 和对象哈希。省略执行选项与显式 `--dry-run` 等价。

```sh
python3 -m snapvault prune "$repo" --keep 1
```

**12. 确认后执行相同策略。** `applied delete_snapshots=2 delete_objects=2 bytes=10`。
这里回收的是旧的 `alpha` 和 `old` 两段内容，包括换行符。旧快照 ID 不再可用。

```sh
python3 -m snapvault prune "$repo" --keep 1 --apply
```

**13. 校验清理结果。** 输出 `snapshots=1 objects=2 errors=0`，共享对象仍然存在。

```sh
python3 -m snapvault verify "$repo"
```

**14. 在演示仓库的副本上模拟损坏。** 只改动新副本中的一个对象。标准错误包含
`object hash mismatch` 和对象名，汇总为 `snapshots=1 objects=2 errors=1`。

```sh
cp -R "$repo" "$work/damaged"
for obj in "$work/damaged/objects/"*; do printf 'oops\n' > "$obj"; break; done
python3 -m snapvault verify "$work/damaged"
```

演示结束后可删除本次创建的临时目录：

```sh
case "$work" in ./snapvault-demo.??????) rm -r -- "$work" ;; esac
```

## 存储与统计

- `.snapvault` 是格式标记。`objects/<64 位小写 SHA-256>` 保存原始文件内容，
  `snapshots/<ID>.json` 包含 `id`、`entries`、`stats`。ID 由 UTC 微秒时间和清单条目
  规范化 JSON 的 SHA-256 前 12 位组成。`list` 第一列可直接传给 `restore`。
- 每条文件记录含 `type=file`、相对 `path`、字节数 `size`、`hash`、纳秒级 Unix
  修改时间 `mtime`。子目录记录 `type=dir`、`path`、`mtime`，因此空目录也能恢复。
  不保存根目录属性、权限、所有者、扩展属性、硬链接关系或符号链接。
- `added`、`changed`、`deleted`、`unchanged` 按普通文件路径和内容计算，改名算一次删除
  和一次新增。`added_bytes`、`changed_bytes` 用新大小，`deleted_bytes` 用旧大小。
  仅改时间不算内容变化，但新清单仍记录新时间。
- `stored_bytes` 为新写入的对象字节数，`reused_bytes` 为已有对象或本轮重复内容节省的字节数。
  两者之和等于本次快照的文件总字节数，和增删改统计不能相加。每次仍会流式读取源文件算哈希，
  不靠大小或时间戳猜测；已存在的对象经校验后复用，不重复拷贝。改动大文件的一小段也会存一个新对象。

## 忽略与安全边界

- 只读取源目录根部普通文件 `.snapignore`，它本身不备份。每行一条区分大小写的 UTF-8 glob，
  忽略空行和 `#` 开头的注释。`*.tmp` 匹配任意层同名模式，`cache/` 只排除同名目录及其子树，
  `/root.txt` 只匹配根部，`logs/*.log` 按相对路径匹配。使用 `fnmatch`，`*` 可跨 `/`，
  不支持 `!` 反选或嵌套规则文件。跳过符号链接（含断链、目录链接）和特殊文件并分别计数。
- 恢复前检查清单、路径和目标类型，拒绝绝对路径、空段、`.`、`..`、反斜杠、冒号、NUL、
  重复路径、非法父目录和目标路径上的符号链接。`--force` 也不能绕过这些检查。文件先在目标内
  暂存并逐个校验，全部通过后才逐文件替换，最后恢复目录时间；需留足整份快照的空间。
  文件替换不是整个目录的原子事务，请勿在恢复时并发改动目标。
- `verify` 检查所有清单、缺失引用及全部对象（包括无引用对象），报告错误但不修复。
  本地仓库是明文的，哈希不能代替加密、身份认证或独立的异地备份。
- `prune` 取保留清单的引用并集，先删过期清单，再回收剩余的无引用对象。即使快照数不超限，
  也会回收孤立对象。遇到异常清单、异常对象路径或保留快照缺少对象时停止，不代替全仓校验。
  **`--keep 0 --apply` 会删除全部快照和对象。** 建议先 `verify`，再预览，最后执行。
- 备份和实际清理使用仓库内的 `.write-lock` 目录互斥。异常终止后若锁残留，先确认没有写入进程，
  再移除空锁目录并校验仓库。备份不是文件系统级瞬时快照，建议在源目录稳定时运行。

## 退出码与测试

成功返回 0；文件、仓库、安全检查或校验错误返回 1，诊断写入标准错误；参数错误返回 2。
在项目根目录执行专项和全量测试，临时文件留在当前目录：

```sh
TMPDIR="$PWD" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_snapvault
TMPDIR="$PWD" PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover
```
