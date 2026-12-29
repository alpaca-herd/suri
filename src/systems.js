import alpineEn from './manuals/alpine.en.md?raw'
import alpineZh from './manuals/alpine.zh.md?raw'
import cpmEn from './manuals/cpm.en.md?raw'
import cpmZh from './manuals/cpm.zh.md?raw'
import linuxEn from './manuals/linux.en.md?raw'
import linuxZh from './manuals/linux.zh.md?raw'

// The first character of the line starts the machine and sets the width of its screen, in columns.
export const STARTS = { 32: '¡', 40: '¢', 48: '£', 56: '¤', 64: '¥', 72: '¦', 80: '§', 96: '°', 112: '±' }
// Every character adds to the work that the browser grants one shaping call. This one is drawn as nothing.
export const PAD = '·'
// Two letters of two scripts, drawn as nothing. They keep Chrome from reusing an older result.
export const TAIL = 'Αあ'

export const REPOSITORY = 'alpaca-herd/suri'

// The first one starts by default. What a system is made of is told in both languages: see system.* in i18n.js.
export const SYSTEMS = [
  {
    id: 'linux',
    name: 'Linux 7.3.9 + Alpine Shell',
    file: 'Linux.ttf',
    license: 'GPL-2.0-only.txt',
    enter: '`',
    rows: 50,
    padding: 64000, // its commands need more work. Firefox can only use the first half
    manual: { zh: linuxZh, en: linuxEn }
  },
  {
    id: 'cpm',
    name: 'CP/M 2.2',
    file: 'CPM.ttf',
    license: 'LicenseRef-CPM.txt',
    enter: '!',
    rows: 40,
    padding: 16000,
    manual: { zh: cpmZh, en: cpmEn }
  },
  {
    id: 'alpine',
    name: 'Alpine Shell (No Kernel)',
    file: 'Alpine.ttf',
    license: 'GPL-2.0-only.txt',
    enter: '`',
    rows: 50,
    padding: 32000,
    manual: { zh: alpineZh, en: alpineEn }
  }
]

export const fontUrl = (system) => `${import.meta.env.BASE_URL}fonts/${system.file}`
export const licenseUrl = (system) => `${import.meta.env.BASE_URL}licenses/${system.license}`
