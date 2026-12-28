终端里运行的是 Linux 7.3.9 内核，它的第一个进程是 Alpine Linux 3.25.1 官方的 `ash` 命令行。系统调用、文件、`/proc` 和控制台都由内核自己的代码完成，机器码逐条翻译成了字体的字形替换规则。

## 快速开始

启动后停在提示符 `/ #`，直接打字，按回车执行。下面标有“运行”的示例可以一键送进终端。

```run
echo Hello, Linux
```

问问内核的版本：

```run
read v </proc/sys/kernel/osrelease; echo Linux $v
```

再看看有哪些命令：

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
| 没有标记 | 内核已停机，或者浏览器给这次排版的运算量用完了 |

## 文件

根目录下有 `bin`、`dev`、`etc`、`lib`、`proc`、`root` 和 `tmp`。没有 `ls`，用通配符列出目录：

```run
cd /etc; echo *
```

写一个文件，再读回来：

```run
echo 41 >/tmp/n; read n </tmp/n; echo $((n+1))
```

检查文件是否存在、是否为空：

```run
x=/tmp/note; echo draft >$x; [ -s $x ] && echo saved in $x
```

没有 `cat`，可以自己写一个：

```run
show() { while read -r l; do echo "$l"; done; }
show </etc/alpine-release
```

系统自带的 `/etc/motd` 和 `/etc/hostname` 也能改，重置后恢复原样。

## 内核

### 内核提供的信息

`/proc` 里的内容不在磁盘上，读取时才由内核算出来：

```run
read n </proc/self/comm; echo I am $n, process $$
```

```run
[ -d /proc/1 ] && echo process 1 is running
```

这台机器没有时钟，所以运行时间总是零：

```run
read up idle </proc/uptime; echo up $up seconds
```

### 设备

```run
[ -c /dev/null ] && echo device; [ -L /proc/self ] && echo link
```

### 内核报告的错误

```run
cd /nosuch; echo x >/etc
```

### 停机

shell 是内核的第一个进程。它一退出，内核就会 panic 并停机，之后要按“重置”重新开始：

```run
exit
```

## 变量、循环和函数

这里的 shell 和 `Alpine.ttf` 里的是同一个程序，语法相同。每条命令还要算上内核的部分，所以慢一些：

```run
for i in 1 2 3; do echo $((i*i)); done
```

## 限制

### 只有一个进程

`ls`、`cat` 这类命令是单独的程序，这里没有：

```run
ls
```

管道和 `$(…)` 要复制出新进程。没有内存管理单元的内核做不到，会直接拒绝：

```run
echo one | cat
```

### 内存

空闲内存有 64 KB，约能再放 10 个小文件。

### 字体里没有的部分

整个内核约有 47.5 万条指令，一个字体只放得下 9.1 万条，是按常用命令挑选的。走到没有的部分，机器会停在 `?`。用 `trap` 处理收到的信号就是这样，浮点运算也没有。

### 运算量

字体没有记忆，每按一个键，整个会话都会从头重算一遍。简单命令约需两三秒，读写文件的命令要五秒以上，会话越长越慢。

浏览器给每次排版的运算量有上限。Firefox 里大约够 10 万条机器指令，列出 `/proc` 这类要翻遍内存的命令会更早用完，这时只能重置后输入较短的命令。Chrome 允许更长的文本，前端会自动加长后重试。

### 屏幕

屏幕共 50 行，宽度随窗口变化，超出的文字自动换到下一行。写满 50 行后请重置。

### 不能输入的字符

反引号 `` ` `` 在字体里代表回车，不能输入。中文等非 ASCII 字符也不能输入。

## 工作原理

一个字体可以规定“看到某几个字形相邻时，把其中一个换成别的”，这原本用来做连字。这里把处理器状态、寄存器和内存都表示成字形，每条机器指令对应一条这样的规则。浏览器排版这行文字时，会反复套用规则，直到没有规则可用，内核和程序就这样跑了起来。

- **内核**：由 Linux 7.3.9 的官方源码编译，另加一个约 270 行的补丁，主要是这台机器的屏幕与键盘驱动。
- **程序**：BusyBox 1.38.0-r9 和 musl 1.2.6-r7，官方软件包里的机器码，一个字节都没有改。
- **机器**：一台没有内存管理单元、中断和时钟的 ARM 计算机，内存 16 MB。它只存在于字体里。
- **起点**：启动内核约需 813 万条指令，超出了一次排版的上限。所以字体从内核已经启动、shell 正在等第一次按键的状态开始。

本页的 JavaScript 只负责收集按键，把文字交给浏览器绘制，再读出画面里的字，不参与计算。

## 许可证

Linux 和 BusyBox 都以 [GPL-2.0-only](licenses/GPL-2.0-only.txt) 发布，并且不允许改用更新的版本，所以这个字体整体也是，不提供任何担保。内核的源码、改动和构建脚本在 [third_party/linux](https://github.com/alpaca-herd/suri/tree/main/third_party/linux)。BusyBox 的源码见 [busybox-1.38.0.tar.bz2](https://busybox.net/downloads/busybox-1.38.0.tar.bz2) 和 Alpine 的[构建配方](https://gitlab.alpinelinux.org/alpine/aports/-/tree/670c4c332e98ff2e88db95867c088c82161d1cf5/main/busybox)。musl 使用 [MIT 许可证](licenses/musl-COPYRIGHT.txt)。

本页还用到 IBM Plex 字体（[OFL-1.1](licenses/IBM-Plex-OFL-1.1.txt)）和一些[开源程序库](licenses/packages.md)。页面自身的代码使用 MIT 许可证。
