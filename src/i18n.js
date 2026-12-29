import { computed, ref, watchEffect } from 'vue'

// Every text of the page, in both languages. The manuals are in manuals/, one file per language.
const MESSAGES = {
  zh: {
    'page.title': 'SURI 控制台',
    'page.description': '在浏览器自带的字体引擎里运行的操作系统：Linux 内核、官方 Alpine Linux 的 shell 与原版 CP/M 2.2。',
    'page.eyebrow': 'SURI 控制台',
    'page.heading': '装在字体里的操作系统',
    'page.lead': '终端里的画面由浏览器自带的字体引擎算出，机器码、内存和屏幕都在选中的字体文件里。',
    'theme.dark': '暗色主题',
    'theme.light': '亮色主题',
    'language.label': '界面语言',
    'repo.label': 'GitHub 仓库',
    'repo.stars': 'GitHub 仓库，{stars} 个 star',

    'fonts.eyebrow': '字体文件',
    'fonts.heading': '选择要启动的系统',
    'fonts.open': '打开本地字体…',
    'fonts.openHint': '用你自己构建的字体代替当前系统的字体。文件只在本机读取。',
    'fonts.progress': '字体下载进度',
    'fonts.size': '大小',
    'fonts.glyphs': '字形',
    'fonts.lookups': '查找表',
    'fonts.license': '许可证',

    'manual.eyebrow': '操作指南',
    'manual.label': '{name} 操作指南',
    'manual.contents': '目录',
    'manual.run': '运行',

    'terminal.eyebrow': '终端',
    'terminal.input': '终端输入',
    'terminal.smaller': '缩小文字',
    'terminal.larger': '放大文字',
    'terminal.copy': '复制屏幕',
    'terminal.copied': '已复制屏幕上的文字',
    'terminal.copyFailed': '浏览器不允许访问剪贴板',
    'terminal.reset': '重置',
    'terminal.resetHint': '清空会话，机器重新开始（Ctrl+L）',
    'terminal.loading': '正在载入字体',
    'terminal.columns': '{n} 列',
    'terminal.shaped': '上次整形 {n} s',
    'terminal.typed': '已输入 {n} 个字符',
    'terminal.keys': '↑ ↓ 历史 · Ctrl+U 清行',

    'status.error': '无法运行',
    'status.loading': '载入字体',
    'status.busy': '整形中',
    'status.busyFor': '整形中 {n} s',
    'status.exhausted': '预算用完',
    'status.over': '已退出',
    'status.waiting': '等待输入',
    'status.stopped': '已停机',
    'status.preparing': '准备中',

    'advice.stopped': '机器走到了字体里没有的代码或数据，所以停在这里，不会给出错误结果。重置后可以继续试别的命令。',
    'advice.exhausted':
      '浏览器给一次排版的运算量是有限的，不够算完这个会话，画面停在上一次的结果。每次按键都会从头重放整个会话，请退格缩短，或重置后输入较短的命令。',
    'advice.over': '机器已经退出。重置后可以重新开始。',
    'advice.full': '屏幕只有 {n} 行，再往后的输出会叠在最后一行。请重置会话。',

    'notice.ascii': '只能输入 ASCII 字符。',
    'notice.enter.alpine': '反引号在这个字体里代表回车，不能输入。命令替换请写成 $(…)。',
    'notice.enter.linux': '反引号在这个字体里代表回车，不能输入。',
    'notice.enter.cpm': '感叹号在这个字体里代表回车，不能输入。',

    'error.download': '字体载入失败：{reason}',
    'error.server': '服务器返回 {status}',
    'error.file': '无法打开 {name}：{reason}',
    'error.notFont': '这不是 TrueType 或 OpenType 字体',
    'error.noRules': '这个文件没有字形替换表，里面没有可运行的机器',
    'error.refused': '浏览器不接受这个字体：{reason}',
    'error.silent': '这个字体启动后什么也没有显示，它不是当前选中的系统。',
    'error.worker': '绘制线程无法启动',

    'system.linux.program': 'Linux 7.3.9 + ash',
    'system.linux.summary': '真正的 Linux 内核，有文件和 /proc，运行 Alpine 官方的 shell。每条命令约需几秒。',
    'system.linux.license': 'GPL-2.0-only',
    'system.cpm.program': 'CCP + BDOS（1979）',
    'system.cpm.summary': 'Digital Research 的原版命令处理器与文件系统，从冷启动开始运行。',
    'system.cpm.license': 'DRDOS, Inc. 授权',
    'system.alpine.program': 'ash（BusyBox 1.38.0）',
    'system.alpine.summary': '同一个 Alpine shell，用自写的替身代替内核。没有文件，但反应更快。',
    'system.alpine.license': 'GPL-2.0-only'
  },
  en: {
    'page.title': 'SURI Console',
    'page.description': "Operating systems that run in the browser's own font engine: a Linux kernel, the official shell of Alpine Linux and the original CP/M 2.2.",
    'page.eyebrow': 'SURI Console',
    'page.heading': 'Operating systems inside a font',
    'page.lead': "The browser's own font engine computes the picture in the terminal. The machine code, the memory and the screen are all in the font file you select.",
    'theme.dark': 'Dark theme',
    'theme.light': 'Light theme',
    'language.label': 'Language',
    'repo.label': 'Repository on GitHub',
    'repo.stars': 'Repository on GitHub, stars: {stars}',

    'fonts.eyebrow': 'Font file',
    'fonts.heading': 'Choose a system to start',
    'fonts.open': 'Open a local font…',
    'fonts.openHint': 'Use a font that you built yourself for the selected system. The file is only read on this device.',
    'fonts.progress': 'Download progress of the font',
    'fonts.size': 'Size',
    'fonts.glyphs': 'Glyphs',
    'fonts.lookups': 'Lookups',
    'fonts.license': 'License',

    'manual.eyebrow': 'Manual',
    'manual.label': 'Manual for {name}',
    'manual.contents': 'Contents',
    'manual.run': 'Run',

    'terminal.eyebrow': 'Terminal',
    'terminal.input': 'Terminal input',
    'terminal.smaller': 'Smaller text',
    'terminal.larger': 'Larger text',
    'terminal.copy': 'Copy screen',
    'terminal.copied': 'Copied the text on the screen',
    'terminal.copyFailed': 'The browser does not allow access to the clipboard',
    'terminal.reset': 'Reset',
    'terminal.resetHint': 'Clear the session and restart the machine (Ctrl+L)',
    'terminal.loading': 'Loading the font',
    'terminal.columns': '{n} columns',
    'terminal.shaped': 'Last shaping {n} s',
    'terminal.typed': 'Characters typed: {n}',
    'terminal.keys': '↑ ↓ history · Ctrl+U clear line',

    'status.error': 'Cannot run',
    'status.loading': 'Loading font',
    'status.busy': 'Shaping',
    'status.busyFor': 'Shaping {n} s',
    'status.exhausted': 'Out of budget',
    'status.over': 'Exited',
    'status.waiting': 'Waiting for input',
    'status.stopped': 'Stopped',
    'status.preparing': 'Preparing',

    'advice.stopped':
      'The machine reached code or data that the font does not contain. It stops here instead of showing a wrong result. Reset it to try another command.',
    'advice.exhausted':
      'The browser limits the work of one layout, and this session needs more. The screen still shows the last result. Every key replays the whole session from the start, so delete some text, or reset and type a shorter command.',
    'advice.over': 'The machine has exited. Reset it to start again.',
    'advice.full': 'The screen has only {n} rows. Further output lands on top of the last one. Please reset the session.',

    'notice.ascii': 'Only ASCII characters can be typed.',
    'notice.enter.alpine': 'The backquote stands for Enter in this font and cannot be typed. Write command substitution as $(…).',
    'notice.enter.linux': 'The backquote stands for Enter in this font and cannot be typed.',
    'notice.enter.cpm': 'The exclamation mark stands for Enter in this font and cannot be typed.',

    'error.download': 'The font could not be loaded: {reason}',
    'error.server': 'the server answered {status}',
    'error.file': 'Cannot open {name}: {reason}',
    'error.notFont': 'this is not a TrueType or OpenType font',
    'error.noRules': 'this file has no glyph substitution table, so there is no machine in it',
    'error.refused': 'The browser does not accept this font: {reason}',
    'error.silent': 'This font shows nothing after its start. It is not the selected system.',
    'error.worker': 'The drawing thread could not start',

    'system.linux.program': 'Linux 7.3.9 + ash',
    'system.linux.summary': 'A real Linux kernel with files and /proc, running the official shell of Alpine Linux. A command takes a few seconds.',
    'system.linux.license': 'GPL-2.0-only',
    'system.cpm.program': 'CCP + BDOS (1979)',
    'system.cpm.summary': 'The original command processor and file system by Digital Research, running from a cold start.',
    'system.cpm.license': 'Grant by DRDOS, Inc.',
    'system.alpine.program': 'ash (BusyBox 1.38.0)',
    'system.alpine.summary': 'The same Alpine shell on a small stand-in for the kernel. It has no files, but it answers faster.',
    'system.alpine.license': 'GPL-2.0-only'
  }
}

export const LANGUAGES = [
  { value: 'zh', label: '中文', tag: 'zh-CN' },
  { value: 'en', label: 'English', tag: 'en' }
]

const KEY = 'suri-language'
const saved = localStorage.getItem(KEY)

/** The visitor's choice, or else the language of the browser. */
export const language = ref(saved in MESSAGES ? saved : /^zh\b/i.test(navigator.language) ? 'zh' : 'en')
export const tag = computed(() => LANGUAGES.find((l) => l.value === language.value).tag)

export function choose(value) {
  language.value = value
  localStorage.setItem(KEY, value)
}

/** The text for a key. Braces in it name the values to insert. A value may be a message of its own. */
export function t(key, values = {}) {
  const text = MESSAGES[language.value][key]
  if (text === undefined) throw new Error(`no text for ${key}`)
  return text.replace(/\{(\w+)\}/g, (_, name) => say(values[name]))
}

/** Texts travel through the program as { key, values }, so that they change with the language. */
export const say = (message) => (message?.key ? t(message.key, message.values) : String(message ?? ''))
export const text = (key, values) => ({ key, values })

/** An error that carries such a text. Other errors come from the browser and speak its language. */
export class Failure extends Error {
  constructor(key, values) {
    super(key)
    this.text = text(key, values)
  }
}
export const reason = (error) => error.text ?? error.message

watchEffect(() => {
  document.documentElement.lang = tag.value
  document.title = t('page.title')
  document.querySelector('meta[name="description"]')?.setAttribute('content', t('page.description'))
})
