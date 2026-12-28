终端里运行的是 Alpine Linux 3.25.1 官方软件包里的 `ash` 命令行。它的机器码一个字节都没有改，只是逐条翻译成了字体的字形替换规则。

## 快速开始

启动后停在提示符 `/ #`，直接打字，按回车执行。下面标有“运行”的示例可以一键送进终端。

```run
echo Hello, Alpine
```

先看看有哪些命令：

```run
help
```

### 按键

| 按键 | 作用 |
|---|---|
| 回车 | 执行这一行 |
| 退格 | 删除当前行的上一个字符，按住 Ctrl 清空整行 |
| ↑ ↓ | 翻看之前输入过的行 |
| Ctrl+L | 重置会话，机器重新开始 |

### 状态标记

| 屏幕末尾 | 含义 |
|---|---|
| `_` | 正在等你输入 |
| `?` | 走到了字体里没有的代码或数据，机器停下，不会给出错误结果 |
| 没有标记 | 机器已退出，或者浏览器给这次排版的运算量用完了 |

## 变量与算术

```run
name=World; echo "Hello, $name"
```

算术展开支持加减乘除、取余、乘方、位运算、比较和十六进制：

```run
echo $((6*7)) $((2**10)) $((0xff & 0x0f)) $((17%5))
```

参数展开可以截取、替换和取长度：

```run
x=foobar; echo ${x%bar} ${x#foo} ${x/o/0} ${#x}
```

## 流程控制

### 条件

```run
if [ 3 -lt 5 ]; then echo yes; else echo no; fi
```

```run
case hello in h*o) echo matched;; *) echo other;; esac
```

### 循环

```run
for i in 1 2 3; do echo $((i*i)); done
```

循环每多一圈，整行就要多算一遍。圈数太多会超出浏览器给的运算量，见[运算量](#m-运算量)。

### 函数

```run
greet() { echo "Hi, $1"; }
greet Alpine
```

## 格式化输出

```run
printf '%05d|%-6s|%x\n' 42 abc 255
```

`%e`、`%f` 和 `%g` 需要浮点运算，字体里没有，机器会停在 `?`。

## 内建命令

下列命令都在 shell 内部实现，不需要别的程序：

`.` `:` `[` `[[` `alias` `bg` `break` `cd` `command` `continue` `echo` `eval` `exec` `exit` `export` `false` `fg` `getopts` `hash` `help` `history` `jobs` `kill` `let` `local` `printf` `pwd` `read` `readonly` `return` `set` `shift` `source` `test` `times` `trap` `true` `type` `ulimit` `umask` `unalias` `unset` `wait`

## 限制

### 没有文件和进程

`ls`、`cat` 这类命令是单独的程序，要从磁盘载入并创建进程。这里没有磁盘，所以会看到 shell 自己的报错：

```run
ls
```

管道和 `$(…)` 同样需要新进程，也不可用。

### 运算量

字体没有记忆，每按一个键，整个会话都会从头重算一遍。简单命令约需一两秒，会话越长越慢。

浏览器给每次排版的运算量有上限，大约够 16 万条机器指令。Chrome 允许更长的文本，前端会在不够用时自动加长后重试；Firefox 不行，只能重置后输入较短的命令。

### 屏幕

屏幕共 50 行，宽度随窗口变化，超出的文字自动换到下一行。写满 50 行后请重置。

### 不能输入的字符

反引号 `` ` `` 在字体里代表回车，不能输入。中文等非 ASCII 字符也不能输入。

## 工作原理

一个字体可以规定“看到某几个字形相邻时，把其中一个换成别的”，这原本用来做连字。这里把处理器状态、寄存器和内存都表示成字形，每条机器指令对应一条这样的规则。浏览器排版这行文字时，会反复套用规则，直到没有规则可用，程序就这样跑了起来。

- **原版部分**：BusyBox 1.38.0-r9 和 musl 1.2.6-r7，共约 6.7 万条 ARM 指令。
- **自写部分**：792 字节的内核替身，负责读键盘、写屏幕和分配内存。这里没有运行 Linux 内核。
- **起点**：字体从 shell 已经启动、正在等第一次按键的状态开始。

本页的 JavaScript 只负责收集按键，把文字交给浏览器绘制，再读出画面里的字，不参与计算。

## 许可证

BusyBox 以 [GPL-2.0-only](licenses/GPL-2.0-only.txt) 发布，并且不允许改用更新的版本，所以这个字体整体也是，不提供任何担保。源码见 [busybox-1.38.0.tar.bz2](https://busybox.net/downloads/busybox-1.38.0.tar.bz2) 和 Alpine 的[构建配方](https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox)。musl 使用 [MIT 许可证](licenses/musl-COPYRIGHT.txt)。

本页还用到 IBM Plex 字体（[OFL-1.1](licenses/IBM-Plex-OFL-1.1.txt)）和一些[开源程序库](licenses/packages.md)。页面自身的代码使用 MIT 许可证。
