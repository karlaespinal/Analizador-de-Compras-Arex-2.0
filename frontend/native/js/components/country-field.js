import { element } from '../core/dom.js'

// ISO 3166-1, más Kosovo (XK). Nombres en español estables para el registro.
const countries = [
  "Afganistán",
  "Albania",
  "Alemania",
  "Andorra",
  "Angola",
  "Anguila",
  "Antártida",
  "Antigua y Barbuda",
  "Arabia Saudí",
  "Argelia",
  "Argentina",
  "Armenia",
  "Aruba",
  "Australia",
  "Austria",
  "Azerbaiyán",
  "Bahamas",
  "Bangladés",
  "Barbados",
  "Baréin",
  "Bélgica",
  "Belice",
  "Benín",
  "Bermudas",
  "Bielorrusia",
  "Bolivia",
  "Bosnia y Herzegovina",
  "Botsuana",
  "Brasil",
  "Brunéi",
  "Bulgaria",
  "Burkina Faso",
  "Burundi",
  "Bután",
  "Cabo Verde",
  "Camboya",
  "Camerún",
  "Canadá",
  "Caribe neerlandés",
  "Catar",
  "Chad",
  "Chequia",
  "Chile",
  "China",
  "Chipre",
  "Ciudad del Vaticano",
  "Colombia",
  "Comoras",
  "Corea del Norte",
  "Corea del Sur",
  "Costa de Marfil",
  "Costa Rica",
  "Croacia",
  "Cuba",
  "Curazao",
  "Dinamarca",
  "Dominica",
  "Ecuador",
  "Egipto",
  "El Salvador",
  "Emiratos Árabes Unidos",
  "Eritrea",
  "Eslovaquia",
  "Eslovenia",
  "España",
  "Estados Unidos",
  "Estonia",
  "Esuatini",
  "Etiopía",
  "Filipinas",
  "Finlandia",
  "Fiyi",
  "Francia",
  "Gabón",
  "Gambia",
  "Georgia",
  "Ghana",
  "Gibraltar",
  "Granada",
  "Grecia",
  "Groenlandia",
  "Guadalupe",
  "Guam",
  "Guatemala",
  "Guayana Francesa",
  "Guernesey",
  "Guinea",
  "Guinea Ecuatorial",
  "Guinea-Bisáu",
  "Guyana",
  "Haití",
  "Honduras",
  "Hong Kong",
  "Hungría",
  "India",
  "Indonesia",
  "Irak",
  "Irán",
  "Irlanda",
  "Isla Bouvet",
  "Isla de Man",
  "Isla de Navidad",
  "Isla Norfolk",
  "Islandia",
  "Islas Aland",
  "Islas Caimán",
  "Islas Cocos",
  "Islas Cook",
  "Islas Feroe",
  "Islas Georgia del Sur y Sandwich del Sur",
  "Islas Heard y McDonald",
  "Islas Malvinas",
  "Islas Marianas del Norte",
  "Islas Marshall",
  "Islas menores alejadas de EE. UU.",
  "Islas Pitcairn",
  "Islas Salomón",
  "Islas Turcas y Caicos",
  "Islas Vírgenes Británicas",
  "Islas Vírgenes de EE. UU.",
  "Israel",
  "Italia",
  "Jamaica",
  "Japón",
  "Jersey",
  "Jordania",
  "Kazajistán",
  "Kenia",
  "Kirguistán",
  "Kiribati",
  "Kosovo",
  "Kuwait",
  "Laos",
  "Lesoto",
  "Letonia",
  "Líbano",
  "Liberia",
  "Libia",
  "Liechtenstein",
  "Lituania",
  "Luxemburgo",
  "Macao",
  "Macedonia del Norte",
  "Madagascar",
  "Malasia",
  "Malaui",
  "Maldivas",
  "Mali",
  "Malta",
  "Marruecos",
  "Martinica",
  "Mauricio",
  "Mauritania",
  "Mayotte",
  "México",
  "Micronesia",
  "Moldavia",
  "Mónaco",
  "Mongolia",
  "Montenegro",
  "Montserrat",
  "Mozambique",
  "Myanmar (Birmania)",
  "Namibia",
  "Nauru",
  "Nepal",
  "Nicaragua",
  "Níger",
  "Nigeria",
  "Niue",
  "Noruega",
  "Nueva Caledonia",
  "Nueva Zelanda",
  "Omán",
  "Países Bajos",
  "Pakistán",
  "Palaos",
  "Palestina",
  "Panamá",
  "Papúa Nueva Guinea",
  "Paraguay",
  "Perú",
  "Polinesia Francesa",
  "Polonia",
  "Portugal",
  "Puerto Rico",
  "Reino Unido",
  "República Centroafricana",
  "República del Congo",
  "República Democrática del Congo",
  "República Dominicana",
  "Reunión",
  "Ruanda",
  "Rumanía",
  "Rusia",
  "Sáhara Occidental",
  "Samoa",
  "Samoa Americana",
  "San Bartolomé",
  "San Cristóbal y Nieves",
  "San Marino",
  "San Martín (parte francesa)",
  "San Martín (parte neerlandesa)",
  "San Pedro y Miquelón",
  "San Vicente y las Granadinas",
  "Santa Elena",
  "Santa Lucía",
  "Santo Tomé y Príncipe",
  "Senegal",
  "Serbia",
  "Seychelles",
  "Sierra Leona",
  "Singapur",
  "Siria",
  "Somalia",
  "Sri Lanka",
  "Sudáfrica",
  "Sudán",
  "Sudán del Sur",
  "Suecia",
  "Suiza",
  "Surinam",
  "Svalbard y Jan Mayen",
  "Tailandia",
  "Taiwán",
  "Tanzania",
  "Tayikistán",
  "Territorio Británico del Océano Índico",
  "Territorios Australes Franceses",
  "Timor Oriental",
  "Togo",
  "Tokelau",
  "Tonga",
  "Trinidad y Tobago",
  "Túnez",
  "Turkmenistán",
  "Turquía",
  "Tuvalu",
  "Ucrania",
  "Uganda",
  "Uruguay",
  "Uzbekistán",
  "Vanuatu",
  "Venezuela",
  "Vietnam",
  "Wallis y Futuna",
  "Yemen",
  "Yibuti",
  "Zambia",
  "Zimbabue",
]

const normalize = text => text.trim().toLowerCase().normalize('NFD').replace(/\p{M}/gu, '')
const choices = countries.map(name => ({ name, key: normalize(name) }))

export function countryField() {
  const field = element('div', 'auth-field auth-country')
  const label = element('label', '', 'País')
  const input = element('input')
  input.id = 'signup-country'
  label.htmlFor = input.id
  input.name = 'country'
  input.required = true
  input.maxLength = 80
  input.autocomplete = 'off'
  input.spellcheck = false
  input.placeholder = 'Busca o selecciona un país'
  input.setAttribute('role', 'combobox')
  input.setAttribute('aria-autocomplete', 'list')
  input.setAttribute('aria-expanded', 'false')
  const list = element('div', 'auth-country-options')
  list.id = 'signup-countries'
  list.hidden = true
  list.setAttribute('role', 'listbox')
  list.setAttribute('aria-label', 'Países y territorios')
  input.setAttribute('aria-controls', list.id)
  field.append(label, input, list)

  let results = []
  let active = -1
  function close() {
    list.hidden = true
    input.setAttribute('aria-expanded', 'false')
    input.removeAttribute('aria-activedescendant')
    active = -1
  }

  function highlight(index) {
    list.children[active]?.setAttribute('aria-selected', 'false')
    active = index
    const item = list.children[index]
    if (!item) {
      input.removeAttribute('aria-activedescendant')
      return
    }
    item.setAttribute('aria-selected', 'true')
    input.setAttribute('aria-activedescendant', item.id)
    if (item.offsetTop < list.scrollTop) list.scrollTop = item.offsetTop
    else if (item.offsetTop + item.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = item.offsetTop + item.offsetHeight - list.clientHeight
    }
  }

  function show(filter) {
    const key = normalize(input.value)
    results = filter && key ? choices.filter(item => item.key.includes(key)) : choices
    const exact = results.findIndex(item => item.key === key)
    list.replaceChildren(...results.map(({ name }, index) => {
      const option = element('div', 'auth-country-option', name)
      option.id = 'signup-country-' + index
      option.setAttribute('role', 'option')
      option.setAttribute('aria-selected', 'false')
      option.addEventListener('click', () => select(results[index]))
      return option
    }))
    if (!results.length) list.append(element('div', 'auth-country-empty', 'No se encontraron países'))
    const bounds = input.getBoundingClientRect()
    list.classList.toggle('opens-up', window.innerHeight - bounds.bottom < 240 && bounds.top > 240)
    list.hidden = false
    list.scrollTop = 0
    input.setAttribute('aria-expanded', 'true')
    highlight(exact >= 0 ? exact : filter && key && results.length ? 0 : -1)
  }

  function validate() {
    const key = normalize(input.value)
    const match = choices.find(item => item.key === key)
    input.setCustomValidity(input.value && !match ? 'Selecciona un país de la lista.' : '')
    return match
  }

  function select(item) {
    if (item) {
      input.value = item.name
      input.setCustomValidity('')
    }
    close()
  }

  input.addEventListener('focus', () => {
    show(false)
    input.select()
  })
  input.addEventListener('click', () => {
    if (list.hidden) show(false)
  })
  input.addEventListener('input', () => {
    validate()
    show(true)
  })
  input.addEventListener('change', () => select(validate()))
  input.addEventListener('blur', () => select(validate()))
  input.addEventListener('keydown', event => {
    if (event.isComposing) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (list.hidden) show(false)
      if (!results.length) return
      const step = event.key === 'ArrowDown' ? 1 : -1
      highlight(active < 0 && step < 0 ? results.length - 1 : (active + step + results.length) % results.length)
    } else if (!list.hidden && event.key === 'Enter') {
      event.preventDefault()
      if (active >= 0) select(results[active])
    } else if (!list.hidden && event.key === 'Escape') {
      event.preventDefault()
      close()
    }
  })
  // Mantener el foco en el campo mientras se elige una opción.
  list.addEventListener('mousedown', event => event.preventDefault())
  return field
}
