const root = document.documentElement
const toggle = document.getElementById('tema')
let initial
try { initial = localStorage.getItem('arex-native-theme') } catch { /* modo privado */ }
function setTheme(dark) {
  root.dataset.theme = dark ? 'dark' : 'light'
  toggle.textContent = dark ? 'Modo claro' : 'Modo oscuro'
}
setTheme(initial === 'dark' || (initial !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches))
toggle.hidden = false
toggle.addEventListener('click', () => setTheme(root.dataset.theme !== 'dark'))

const index = document.querySelector('.legal-grid nav details')
const compact = matchMedia('(max-width: 860px)')
index.open = !compact.matches
compact.addEventListener('change', () => { index.open = !compact.matches })
const links = [...document.querySelectorAll('.legal-grid nav a')]
const sections = links.map(link => document.getElementById(link.hash.slice(1)))
function highlight() {
  let active = 0
  sections.forEach((section, i) => {
    if (section.getBoundingClientRect().top <= 96) active = i
  })
  if (window.scrollY + window.innerHeight >= root.scrollHeight - 2) active = links.length - 1
  links.forEach((link, i) => {
    if (i === active) link.setAttribute('aria-current', 'location')
    else link.removeAttribute('aria-current')
  })
}
window.addEventListener('scroll', highlight, { passive: true })
window.addEventListener('resize', highlight)
highlight()
