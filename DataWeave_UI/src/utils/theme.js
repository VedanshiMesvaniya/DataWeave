const themeMap = {
  'academic-dark': { value: 'academic-dark', mode: 'dark' },
  'academic-light': { value: 'academic-light', mode: 'light' },
}

export function resolveTheme(_theme) {
  // Keep dark theme definitions intact in themeMap/CSS, but force light mode for now.
  return themeMap['academic-light']
}

export function useResolvedTheme(theme) {
  return resolveTheme(theme)
}
