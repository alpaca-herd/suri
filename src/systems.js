import alpineEn from './manuals/alpine.en.md?raw'
import alpineZh from './manuals/alpine.zh.md?raw'
import cpmEn from './manuals/cpm.en.md?raw'
import cpmZh from './manuals/cpm.zh.md?raw'

// The first character of the line starts the machine and sets the width of its screen, in columns.
export const STARTS = { 32: '¡', 40: '¢', 48: '£', 56: '¤', 64: '¥', 72: '¦', 80: '§', 96: '°', 112: '±' }
// Every character adds to the work that the browser grants one shaping call. This one is drawn as nothing.
export const PAD = '·'
// Two letters of two scripts, drawn as nothing. They keep Chrome from reusing an older result.
export const TAIL = 'Αあ'

// What a system is called and what it is made of, in both languages: see system.* in i18n.js.
export const SYSTEMS = [
  {
    id: 'alpine',
    name: 'Alpine Linux 3.25.1',
    file: 'Alpine.ttf',
    license: 'GPL-2.0-only.txt',
    enter: '`',
    rows: 50,
    padding: 32000,
    manual: { zh: alpineZh, en: alpineEn }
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
  }
]

export const fontUrl = (system) => `${import.meta.env.BASE_URL}fonts/${system.file}`
export const licenseUrl = (system) => `${import.meta.env.BASE_URL}licenses/${system.license}`
