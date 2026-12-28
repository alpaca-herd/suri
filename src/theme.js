// Naive UI in the colours of style.css. It needs plain values, because it computes shades of them.
const shared = {
  fontFamily: "'IBM Plex Sans', 'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
  fontFamilyMono: "'IBM Plex Mono', 'Cascadia Code', ui-monospace, monospace",
  borderRadius: '4px',
  borderRadiusSmall: '3px',
  fontSize: '14px'
}

export const light = {
  common: {
    ...shared,
    primaryColor: '#c97b1a',
    primaryColorHover: '#d98d2f',
    primaryColorPressed: '#a8640f',
    primaryColorSuppl: '#c97b1a',
    successColor: '#2a7a3b',
    warningColor: '#b05a00',
    errorColor: '#9b1c1c',
    infoColor: '#8a4f00',
    textColorBase: '#1e1c18',
    textColor1: '#1e1c18',
    textColor2: '#4a4740',
    textColor3: '#6f6a5f',
    bodyColor: '#f7f5f0',
    cardColor: '#ffffff',
    modalColor: '#ffffff',
    popoverColor: '#ffffff',
    borderColor: '#c9c4b8',
    dividerColor: '#c9c4b8',
    hoverColor: '#eeebe3'
  }
}

export const dark = {
  common: {
    ...shared,
    primaryColor: '#e8961e',
    primaryColorHover: '#f5b84a',
    primaryColorPressed: '#c97b1a',
    primaryColorSuppl: '#e8961e',
    successColor: '#4aab5e',
    warningColor: '#e8961e',
    errorColor: '#e07171',
    infoColor: '#f5b84a',
    textColorBase: '#e8e4da',
    textColor1: '#e8e4da',
    textColor2: '#b0ab9f',
    textColor3: '#8d8778',
    bodyColor: '#131210',
    cardColor: '#1f1d1a',
    modalColor: '#1f1d1a',
    popoverColor: '#252320',
    borderColor: '#3a3730',
    dividerColor: '#3a3730',
    hoverColor: '#252320'
  }
}
