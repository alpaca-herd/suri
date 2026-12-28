import alpine from './manuals/alpine.md?raw'
import cpm from './manuals/cpm.md?raw'

// The first character of the line starts the machine and sets the width of its screen, in columns.
export const STARTS = { 32: '¡', 40: '¢', 48: '£', 56: '¤', 64: '¥', 72: '¦', 80: '§', 96: '°', 112: '±' }
// Every character adds to the work that the browser grants one shaping call. This one is drawn as nothing.
export const PAD = '·'
// Two letters of two scripts, drawn as nothing. They keep Chrome from reusing an older result.
export const TAIL = 'Αあ'

export const SYSTEMS = [
  {
    id: 'alpine',
    name: 'Alpine Linux 3.25.1',
    program: 'ash（BusyBox 1.38.0）',
    summary: '官方 armhf 版 BusyBox 与 musl 的原始机器码，配一个自写的内核替身。',
    file: 'Alpine.ttf',
    license: { name: 'GPL-2.0-only', file: 'GPL-2.0-only.txt' },
    enter: '`',
    enterNote: '反引号在这个字体里代表回车，不能输入。命令替换请写成 $(…)。',
    rows: 50,
    padding: 32000,
    manual: alpine
  },
  {
    id: 'cpm',
    name: 'CP/M 2.2',
    program: 'CCP + BDOS（1979）',
    summary: 'Digital Research 的原版命令处理器与文件系统，从冷启动开始运行。',
    file: 'CPM.ttf',
    license: { name: 'DRDOS, Inc. 授权', file: 'LicenseRef-CPM.txt' },
    enter: '!',
    enterNote: '感叹号在这个字体里代表回车，不能输入。',
    rows: 40,
    padding: 16000,
    manual: cpm
  }
]

export const fontUrl = (system) => `${import.meta.env.BASE_URL}fonts/${system.file}`
export const licenseUrl = (system) => `${import.meta.env.BASE_URL}licenses/${system.license.file}`
