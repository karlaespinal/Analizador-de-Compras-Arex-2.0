export default function (component) {
  const { data, setStateValue, parentElement } = component;
  const root = parentElement;
  const limpieza = [];
  const synth = window.speechSynthesis;
  const ttsDebug = (...datos) => {
    if (window.__AREX_TTS_DEBUG__ === true) console.debug("[arex-tts]", ...datos);
  };
  window.__arexAutoLeidos = window.__arexAutoLeidos || new Set();
  window.__arexUtterances = window.__arexUtterances || new Set();
  window.__arexTtsLectores = window.__arexTtsLectores || new Map();
  window.__arexTtsMetrics = window.__arexTtsMetrics || new Map();
  window.__arexTtsDesbloqueado = window.__arexTtsDesbloqueado === true;

  const instalarDesbloqueoTts = () => {
    if (!synth || typeof SpeechSynthesisUtterance === "undefined" || window.__arexTtsUnlockListenerInstalled) return;
    window.__arexTtsUnlockListenerInstalled = true;
    const desbloquear = evento => {
      if (window.__arexTtsDesbloqueado) return;
      const utterance = new SpeechSynthesisUtterance("");
      utterance.volume = 0;
      utterance.onend = utterance.onerror = () => window.__arexUtterances.delete(utterance);
      window.__arexUtterances.add(utterance);
      setTimeout(() => window.__arexUtterances.delete(utterance), 1000);
      try {
        synth.resume?.();
        synth.speak(utterance);
        window.__arexTtsDesbloqueado = true;
        ttsDebug("audio desbloqueado", {evento: evento.type});
      } catch (error) {
        window.__arexUtterances.delete(utterance);
        window.__arexTtsUnlockListenerInstalled = false;
        ttsDebug("falló desbloqueo", {evento: evento.type, error: error?.message});
      }
      ["pointerdown", "keydown", "touchstart"].forEach(nombre =>
        window.removeEventListener(nombre, desbloquear, true)
      );
    };
    ["pointerdown", "keydown", "touchstart"].forEach(nombre =>
      window.addEventListener(nombre, desbloquear, {capture: true, once: true})
    );
  };

  instalarDesbloqueoTts();
  const idioma = data.idioma || "es-419";
  const cacheVoces = window.__arexVozCache || (window.__arexVozCache = {
    voces: [], inicializada: false, espera: null, resolverEspera: null,
    temporizadorEspera: null, listenerInstalado: false, seleccionadas: new Map(),
  });
  const claveVoz = ajustes => [ajustes.uri || "", ajustes.nombre || "", ajustes.idioma || "es-419"].join("\u001f");
  const preferida = (voces, ajustes = data) => {
    if (!voces.length) return null;
    const idiomaPreferido = ajustes.idioma || idioma;
    const guardada = voces.find(voz => voz.voiceURI === ajustes.uri)
      || voces.find(voz => ajustes.nombre && voz.name === ajustes.nombre)
      || null;
    const exacta = voces.find(voz => (voz.lang || "").toLowerCase() === idiomaPreferido.toLowerCase());
    if (exacta) return exacta;
    if (guardada && (guardada.lang || "").toLowerCase().startsWith(idiomaPreferido.slice(0, 2).toLowerCase())) return guardada;
    if (idiomaPreferido.toLowerCase() === "es-419") {
      const latinoamericana = voces.find(voz => /^es-(mx|us|419)/i.test(voz.lang || ""));
      if (latinoamericana) return latinoamericana;
    }
    return voces.find(voz => (voz.lang || "").toLowerCase().startsWith(idiomaPreferido.slice(0, 2).toLowerCase()))
      || guardada
      || voces.find(voz => (voz.lang || "").toLowerCase().startsWith("es"))
      || null;
  };
  const actualizarCacheVoces = (forzar = false) => {
    if (synth && typeof synth.getVoices === "function" && (forzar || !cacheVoces.inicializada)) {
      const lista = synth.getVoices();
      cacheVoces.inicializada = true;
      cacheVoces.voces = lista;
    }
    return cacheVoces.voces;
  };
  const resolverEsperaVoces = () => {
    if (!cacheVoces.resolverEspera) return;
    clearTimeout(cacheVoces.temporizadorEspera);
    cacheVoces.temporizadorEspera = null;
    const resolver = cacheVoces.resolverEspera;
    cacheVoces.resolverEspera = null;
    cacheVoces.espera = null;
    resolver(cacheVoces.voces);
  };
  if (synth?.addEventListener && !cacheVoces.listenerInstalado) {
    cacheVoces.listenerInstalado = true;
    synth.addEventListener("voiceschanged", () => {
      actualizarCacheVoces(true);
      cacheVoces.seleccionadas.clear();
      if (cacheVoces.voces.length) resolverEsperaVoces();
    });
  }
  const obtenerVoces = () => actualizarCacheVoces();
  const esperarVoces = () => {
    const disponibles = obtenerVoces();
    if (disponibles.length) return Promise.resolve(disponibles);
    if (!synth || typeof synth.addEventListener !== "function") return Promise.resolve([]);
    if (cacheVoces.espera) return cacheVoces.espera;
    cacheVoces.espera = new Promise(resolve => {
      cacheVoces.resolverEspera = resolve;
      cacheVoces.temporizadorEspera = setTimeout(() => {
        actualizarCacheVoces(true);
        resolverEsperaVoces();
      }, 1400);
    });
    return cacheVoces.espera;
  };
  const precalentarVoz = ajustes => {
    const clave = claveVoz(ajustes);
    const voces = obtenerVoces();
    if (voces.length) {
      cacheVoces.seleccionadas.set(clave, preferida(voces, ajustes));
      return;
    }
    esperarVoces().then(lista => {
      if (lista.length) cacheVoces.seleccionadas.set(clave, preferida(lista, ajustes));
    });
  };
  precalentarVoz(data);

  const mostrarDiagnostico = async () => {
    const version = root.querySelector("#diag-streamlit");
    const contexto = root.querySelector("#diag-contexto");
    const permiso = root.querySelector("#diag-permiso");
    const dispositivos = root.querySelector("#diag-dispositivos");
    const voces = root.querySelector("#diag-voces");
    if (version) version.textContent = `Streamlit ${data.streamlit_version}: ${data.streamlit_audio_supported ? "compatible con audio" : "requiere 1.52 o posterior para audio"}.`;
    if (contexto) contexto.textContent = `Contexto seguro: ${window.isSecureContext ? "sí" : "no; usa HTTPS o localhost"}.`;
    if (permiso) {
      try {
        const estado = await navigator.permissions.query({ name: "microphone" });
        permiso.textContent = `Permiso de micrófono: ${estado.state}.`;
      } catch (_) {
        permiso.textContent = "Permiso de micrófono: el navegador no expone este diagnóstico.";
      }
    }
    if (dispositivos) {
      try {
        const entradas = (await navigator.mediaDevices?.enumerateDevices?.() || []).filter(d => d.kind === "audioinput");
        dispositivos.textContent = `Micrófonos detectados: ${entradas.length}.`;
      } catch (_) {
        dispositivos.textContent = "Micrófonos detectados: no se pudo consultar la lista.";
      }
    }
    if (voces) {
      const lista = obtenerVoces();
      const espanolas = lista.filter(voz => (voz.lang || "").toLowerCase().startsWith("es"));
      voces.textContent = `Voces en español disponibles: ${espanolas.length}.`;
    }
  };

  if (data.mode === "reader" || data.mode === "stream") {
    const panel = root.querySelector("#lector");
    const escuchar = root.querySelector("#escuchar");
    const detener = root.querySelector("#detener");
    const estado = root.querySelector("#estado-lectura");
    if (!synth || typeof SpeechSynthesisUtterance === "undefined") {
      panel.hidden = true;
      return () => {};
    }
    panel.hidden = false;
    const id = String(data.message_id || "");
    let lector = window.__arexTtsLectores.get(id);
    if (!lector) {
      lector = {
        id, activa: false, indice: 0, token: 0, reintentos: 0, chunks: [],
        autoIntentado: false, temporizador: null, watchdog: null,
        utterance: null, limpiezaPendiente: null, versionRender: 0,
        streaming: false, queuedChunks: 0, done: true, cancelado: false,
        voz: null, claveVoz: "", metricas: null,
      };
      window.__arexTtsLectores.set(id, lector);
    }
    if (lector.limpiezaPendiente) clearTimeout(lector.limpiezaPendiente);
    lector.limpiezaPendiente = null;
    lector.versionRender += 1;
    const versionRender = lector.versionRender;
    const chunksRecibidos = Array.isArray(data.chunks) ? data.chunks : [];
    if (data.mode === "stream") {
      if (!lector.streaming) {
        lector.streaming = true;
        lector.queuedChunks = 0;
        lector.indice = 0;
        lector.cancelado = false;
      }
      const llegaronNuevosChunks = chunksRecibidos.length > lector.queuedChunks;
      for (let indice = lector.queuedChunks; indice < chunksRecibidos.length; indice += 1) {
        lector.chunks.push(chunksRecibidos[indice]);
      }
      lector.queuedChunks = Math.max(lector.queuedChunks, chunksRecibidos.length);
      lector.done = Boolean(data.done);
      if (llegaronNuevosChunks && !lector.metricas) {
        const ahora = performance.now();
        const python = data.metricas || {};
        lector.metricas = {
          primeraRecepcionNavegadorMs: ahora,
          primerTextoGeminiMs: python.primer_texto_ms ?? null,
          primerFragmentoListoMs: python.primer_segmento_ms ?? null,
          tiempoPythonTextoAFragmentoMs: Number.isFinite(python.primer_texto_ms)
            && Number.isFinite(python.primer_segmento_ms)
            ? python.primer_segmento_ms - python.primer_texto_ms : null,
        };
        window.__arexTtsMetrics.set(id, lector.metricas);
        while (window.__arexTtsMetrics.size > 50) {
          window.__arexTtsMetrics.delete(window.__arexTtsMetrics.keys().next().value);
        }
        ttsDebug("primer fragmento recibido", {id, ...lector.metricas});
      }
    } else if (lector.streaming) {
      lector.done = true;
    } else {
      lector.chunks = chunksRecibidos;
      lector.queuedChunks = lector.chunks.length;
      lector.done = true;
    }
    lector.config = data;
    const configVozActual = claveVoz(data);
    if (lector.claveVoz !== configVozActual) {
      lector.claveVoz = configVozActual;
      lector.voz = cacheVoces.seleccionadas.get(configVozActual) || null;
    }
    lector.ui = {estado, escuchar, detener};

    const estadoUI = (mensaje, leyendo = false, requiereGesto = false) => {
      estado.textContent = mensaje;
      escuchar.hidden = leyendo;
      detener.hidden = !leyendo;
      escuchar.classList.toggle("arex-tts-manual-required", requiereGesto);
      escuchar.setAttribute("aria-label", requiereGesto ? "Escuchar respuesta de Arex; requiere un clic" : "Escuchar respuesta de Arex");
    };
    const limpiarTemporizadores = () => {
      clearTimeout(lector.temporizador);
      clearTimeout(lector.watchdog);
      lector.temporizador = null;
      lector.watchdog = null;
    };
    const detenerLector = (mensaje = "Detenido", cancelarSintesis = true, origen = "cancelación") => {
      if (!lector.activa && !lector.utterance) {
        lector.cancelado = true;
        lector.token += 1;
        estadoUI(mensaje, false);
        return;
      }
      ttsDebug("cancel", {id, origen, mensaje});
      lector.token += 1;
      lector.activa = false;
      lector.cancelado = true;
      limpiarTemporizadores();
      if (lector.utterance) window.__arexUtterances.delete(lector.utterance);
      lector.utterance = null;
      if (window.__arexTtsActiveId === id) window.__arexTtsActiveId = null;
      if (cancelarSintesis) synth.cancel();
      estadoUI(mensaje, false);
    };
    const mostrarError = (mensaje, requiereGesto = true) => {
      lector.activa = false;
      lector.cancelado = true;
      limpiarTemporizadores();
      if (lector.utterance) window.__arexUtterances.delete(lector.utterance);
      lector.utterance = null;
      if (window.__arexTtsActiveId === id) window.__arexTtsActiveId = null;
      estadoUI(mensaje, false, requiereGesto);
    };
    const detenerActivoGlobal = (mensaje, origen) => {
      const activo = window.__arexTtsLectores.get(window.__arexTtsActiveId);
      if (!activo) return false;
      ttsDebug("cancel", {id: activo.id, origen, mensaje});
      activo.token += 1;
      activo.activa = false;
      activo.cancelado = true;
      clearTimeout(activo.temporizador);
      clearTimeout(activo.watchdog);
      if (activo.utterance) window.__arexUtterances.delete(activo.utterance);
      activo.utterance = null;
      window.__arexTtsActiveId = null;
      if (activo.ui) {
        activo.ui.estado.textContent = mensaje;
        activo.ui.escuchar.hidden = false;
        activo.ui.detener.hidden = true;
        activo.ui.escuchar.classList.remove("arex-tts-manual-required");
      }
      synth.cancel();
      return true;
    };
    const reproducirFragmento = (token, voz) => {
      if (!lector.activa || token !== lector.token) return;
      if (lector.indice >= lector.chunks.length) {
        lector.activa = false;
        lector.utterance = null;
        if (window.__arexTtsActiveId === id) window.__arexTtsActiveId = null;
        estadoUI(
          lector.streaming && !lector.done ? "Esperando respuesta…" : "Lectura completada",
          lector.streaming && !lector.done,
        );
        return;
      }
      const indiceActual = lector.indice;
      const utterance = new SpeechSynthesisUtterance(lector.chunks[indiceActual]);
      const ajustes = lector.config;
      utterance.lang = voz?.lang || idioma;
      utterance.rate = Number(ajustes.velocidad) || 1;
      utterance.pitch = Number(ajustes.tono) || 1;
      utterance.volume = Number.isFinite(Number(ajustes.volumen)) ? Number(ajustes.volumen) : 1;
      if (voz) utterance.voice = voz;
      lector.utterance = utterance;
      window.__arexUtterances.add(utterance);
      if (indiceActual === 0 && lector.metricas && lector.metricas.solicitudSpeakMs == null) {
        lector.metricas.solicitudSpeakMs = performance.now();
        lector.metricas.recibidoASolicitudSpeakMs = lector.metricas.solicitudSpeakMs
          - lector.metricas.primeraRecepcionNavegadorMs;
      }
      ttsDebug("speak", {id, indice: indiceActual, frase: utterance.text});
      utterance.onstart = () => {
        if (token !== lector.token || lector.utterance !== utterance) return;
        ttsDebug("onstart", {id, indice: indiceActual});
        clearTimeout(lector.watchdog);
        lector.watchdog = null;
        lector.reintentos = 0;
        if (indiceActual === 0) {
          window.__arexAutoLeidos.add(id);
          if (lector.metricas) {
            lector.metricas.inicioEfectivoMs = performance.now();
            lector.metricas.receivedToSpeakMs = lector.metricas.recibidoASolicitudSpeakMs;
            lector.metricas.speakToOnstartMs = lector.metricas.inicioEfectivoMs
              - lector.metricas.solicitudSpeakMs;
            lector.metricas.receivedToOnstartMs = lector.metricas.inicioEfectivoMs
              - lector.metricas.primeraRecepcionNavegadorMs;
            if (Number.isFinite(lector.metricas.tiempoPythonTextoAFragmentoMs)) {
              lector.metricas.firstTextToOnstartEstimateMs = lector.metricas.tiempoPythonTextoAFragmentoMs
                + lector.metricas.receivedToOnstartMs;
            }
            ttsDebug("métricas de inicio de voz", {id, ...lector.metricas});
          }
        }
        estadoUI("Leyendo…", true);
      };
      utterance.onend = () => {
        if (token !== lector.token || lector.utterance !== utterance) return;
        ttsDebug("onend", {id, indice: indiceActual});
        window.__arexUtterances.delete(utterance);
        lector.utterance = null;
        clearTimeout(lector.watchdog);
        lector.indice += 1;
        reproducirFragmento(token, voz);
      };
      utterance.onerror = evento => {
        if (token !== lector.token || lector.utterance !== utterance) return;
        ttsDebug("onerror", {id, indice: indiceActual, error: evento.error});
        window.__arexUtterances.delete(utterance);
        lector.utterance = null;
        clearTimeout(lector.watchdog);
        const bloqueada = evento.error === "not-allowed" || evento.error === "audio-busy";
        mostrarError(
          bloqueada ? "Toca 🔊 para escuchar la respuesta." : "No se pudo reproducir. Toca 🔊 para intentarlo de nuevo.",
          true,
        );
      };
      try {
        synth.speak(utterance);
      } catch (error) {
        ttsDebug("speak lanzó excepción", {id, indice: indiceActual, error: error?.name || error?.message});
        window.__arexUtterances.delete(utterance);
        lector.utterance = null;
        mostrarError("Toca 🔊 para escuchar la respuesta.", true);
        return;
      }
      lector.watchdog = setTimeout(() => {
        if (token !== lector.token || !lector.activa || lector.utterance !== utterance) return;
        ttsDebug("sin onstart", {id, indice: indiceActual, reintentos: lector.reintentos});
        if (lector.reintentos < 1) {
          lector.reintentos += 1;
          window.__arexUtterances.delete(utterance);
          lector.utterance = null;
          const nuevoToken = ++lector.token;
          synth.cancel();
          lector.temporizador = setTimeout(() => reproducirFragmento(nuevoToken, voz), 80);
        } else {
          mostrarError("Toca 🔊 para escuchar la respuesta.", true);
        }
      }, 1500);
    };
    const iniciar = async (automatico = false, continuarStream = false) => {
      if (lector.activa || !lector.chunks.length) return;
      if (lector.cancelado) return;
      if (automatico && !continuarStream && (window.__arexAutoLeidos.has(id) || lector.autoIntentado)) return;
      if (automatico && !continuarStream) lector.autoIntentado = true;
      const anterior = window.__arexTtsLectores.get(window.__arexTtsActiveId);
      if (anterior && anterior !== lector) detenerActivoGlobal("", "otro mensaje");
      if (window.__arexTtsPreviewUtterance) {
        synth.cancel();
        window.__arexTtsPreviewUtterance = null;
      }
      const token = ++lector.token;
      lector.activa = true;
      if (!continuarStream) lector.indice = 0;
      lector.reintentos = 0;
      window.__arexTtsActiveId = id;
      ttsDebug("iniciar", {id, automatico, auto_play: data.auto_play});
      window.dispatchEvent(new CustomEvent("arex-tts-start", {detail: {id}}));
      estadoUI("Preparando lectura…", true);
      const vozConfigKey = claveVoz(lector.config);
      let voz = lector.claveVoz === vozConfigKey ? lector.voz : null;
      if (!voz) voz = cacheVoces.seleccionadas.get(vozConfigKey) || null;
      let voces = obtenerVoces();
      if (!voz && !voces.length) {
        ttsDebug("esperando voces aún no disponibles", {id});
        voces = await esperarVoces();
      }
      ttsDebug("resultado esperarVoces", {id, cantidad: voces.length, desdeCache: Boolean(voces.length)});
      if (!lector.activa || token !== lector.token) return;
      const espanolas = voces.filter(vozDisponible => (vozDisponible.lang || "").toLowerCase().startsWith("es"));
      voz = voz || preferida(voces, lector.config);
      lector.voz = voz;
      lector.claveVoz = vozConfigKey;
      if (voz) cacheVoces.seleccionadas.set(vozConfigKey, voz);
      ttsDebug("voz elegida", {id, voz: voz?.name || null, idioma: voz?.lang || null});
      if (!espanolas.length) estado.textContent = "No hay voces en español; se usará la voz predeterminada.";
      try {
        await Promise.resolve(synth.resume?.());
      } catch (_) {
        ttsDebug("resume rechazado", {id});
      }
      reproducirFragmento(token, voz);
    };

    escuchar.onclick = () => {
      lector.cancelado = false;
      iniciar(false, lector.streaming && !lector.done);
    };
    detener.onclick = () => {
      detenerLector("Detenido", true, "botón detener");
      window.dispatchEvent(new CustomEvent("arex-tts-cancel"));
      window.dispatchEvent(new CustomEvent("arex-tts-stop", {detail: {id}}));
    };
    const otroLector = evento => {
      if (evento.detail?.id !== id && (lector.activa || (lector.streaming && !lector.done))) {
        detenerLector("", false, "inicio de otro mensaje");
      }
    };
    const detenerExternamente = () => detenerLector("Detenido", false, "evento global");
    window.addEventListener("arex-tts-start", otroLector);
    window.addEventListener("arex-tts-cancel", detenerExternamente);

    const epoch = Number(data.cancel_epoch) || 0;
    ttsDebug("render reader", {id, auto_play: data.auto_play, epoch});
    if (!Number.isFinite(window.__arexCancelEpoch)) {
      window.__arexCancelEpoch = epoch;
    } else if (epoch > window.__arexCancelEpoch) {
      window.__arexCancelEpoch = epoch;
      ttsDebug("cancel", {id, origen: "cancel_epoch", epoch});
      if (window.__arexTtsActiveId) {
        detenerActivoGlobal("Detenido", "cancel_epoch");
      }
    }
    if (data.mode === "stream" && data.auto_play && !lector.cancelado
        && lector.indice < lector.chunks.length && !lector.activa) {
      ttsDebug("reanudar cola stream", {id, desde: lector.indice, total: lector.chunks.length});
      iniciar(true, true);
    } else if (data.mode === "reader" && data.auto_play
        && !window.__arexAutoLeidos.has(id) && !lector.autoIntentado && !lector.activa) {
      ttsDebug("auto_play solicitado", {id});
      iniciar(true);
    }
    if (data.mode === "stream" && !data.done && !lector.activa
        && lector.indice >= lector.chunks.length && !lector.cancelado) {
      estadoUI("Esperando respuesta…", true);
    }
    return () => {
      window.removeEventListener("arex-tts-start", otroLector);
      window.removeEventListener("arex-tts-cancel", detenerExternamente);
      if (escuchar.onclick) escuchar.onclick = null;
      if (detener.onclick) detener.onclick = null;
      if (data.mode === "stream" && !lector.done) {
        ttsDebug("cleanup stream preservado durante generación", {id});
        if (typeof MutationObserver !== "undefined") {
          const observador = new MutationObserver(() => {
            if (lector.versionRender !== versionRender) {
              observador.disconnect();
              return;
            }
            if (!root.isConnected) {
              observador.disconnect();
              detenerLector("Detenido", true, "desmontaje del chat durante streaming");
              window.__arexTtsLectores.delete(id);
            }
          });
          observador.observe(document.documentElement, {childList: true, subtree: true});
        }
        return;
      }
      lector.limpiezaPendiente = setTimeout(() => {
        if (lector.versionRender !== versionRender) return;
        if (lector.activa) detenerLector("Detenido", true, "desmontaje real del mensaje");
        ttsDebug("lector desmontado", {id});
        window.__arexTtsLectores.delete(id);
      }, 180);
    };
  }

  const configuracion = root.querySelector("#configuracion");
  configuracion.hidden = false;
  const aviso = root.querySelector("#aviso-voz");
  const selector = root.querySelector("#voz-select");
  const resultadoMicrofono = root.querySelector("#resultado-microfono");
  let vozActual = null;
  let vistaPrevia = 0;

  const actualizarVoces = (busquedaFinalizada = false) => {
    const lista = obtenerVoces();
    selector.replaceChildren();
    const prefijoIdioma = idioma.slice(0, 2).toLowerCase();
    let filtradas = lista.filter(voz => (voz.lang || "").toLowerCase().startsWith(prefijoIdioma));
    if (!filtradas.length && prefijoIdioma === "e") filtradas = lista.filter(voz => (voz.lang || "").toLowerCase().startsWith("es"));
    filtradas.sort((a, b) => {
      const prioritaria = voz => idioma.toLowerCase() === "es-419"
        ? /^es-(mx|us|419)/i.test(voz.lang || "")
        : (voz.lang || "").toLowerCase() === idioma.toLowerCase();
      return Number(prioritaria(b)) - Number(prioritaria(a)) || a.name.localeCompare(b.name);
    });
    vozActual = preferida(filtradas.length ? filtradas : lista);
    if (!lista.length) {
      const opcion = document.createElement("option");
      opcion.textContent = busquedaFinalizada ? "No hay voces disponibles" : "Buscando voces del navegador…";
      selector.append(opcion);
      aviso.textContent = busquedaFinalizada
        ? "No se encontraron voces. Instala una voz en español en la configuración de accesibilidad del dispositivo; Edge suele ofrecer voces en línea de buena calidad."
        : "Buscando voces… Si no aparecen, instala una voz en español en la configuración de accesibilidad del dispositivo.";
      return;
    }
    if (!filtradas.length) {
      const opcion = document.createElement("option");
      opcion.textContent = "No hay voces para este idioma";
      selector.append(opcion);
      if (prefijoIdioma === "es") {
        aviso.textContent = "No hay voces en español. Windows: Configuración → Hora e idioma → Voz; macOS: Ajustes → Accesibilidad → Contenido hablado; Android: Ajustes → Texto a voz. Edge suele ofrecer voces en línea de buena calidad.";
      }
    } else {
      for (const voz of filtradas) {
        const opcion = document.createElement("option");
        opcion.value = voz.voiceURI;
        opcion.textContent = `${voz.name} · ${voz.lang} · ${voz.localService ? "En el dispositivo" : "En línea"}`;
        selector.append(opcion);
      }
      if (vozActual) selector.value = vozActual.voiceURI;
    }
    const guardada = data.uri && lista.find(voz => voz.voiceURI === data.uri)
      || data.nombre && lista.find(voz => voz.name === data.nombre);
    if (data.uri || data.nombre) {
      if (!guardada && vozActual) aviso.textContent = `Tu voz «${data.nombre || data.uri}» no está en este dispositivo; usando «${vozActual.name}».`;
      else aviso.textContent = "";
    } else if (vozActual) {
      aviso.textContent = filtradas.length
        ? "Voz recomendada para el idioma seleccionado."
        : `No hay voces en ${idioma}; se usará «${vozActual.name}».`;
    }
  };

  const seleccionarVoz = () => {
    vozActual = obtenerVoces().find(voz => voz.voiceURI === selector.value) || vozActual;
    if (vozActual) {
      setStateValue("event", {
        type: "voice", uri: vozActual.voiceURI, name: vozActual.name, lang: vozActual.lang,
      });
      aviso.textContent = "Voz guardada para este usuario.";
    }
  };
  selector.addEventListener("change", seleccionarVoz);
  const onVocesCambiadas = () => actualizarVoces(true);
  if (synth?.addEventListener) {
    synth.addEventListener("voiceschanged", onVocesCambiadas);
    limpieza.push(() => synth.removeEventListener("voiceschanged", onVocesCambiadas));
  }

  root.querySelector("#probar-voz").addEventListener("click", async () => {
    if (!synth || typeof SpeechSynthesisUtterance === "undefined") {
      aviso.textContent = "Este navegador no admite lectura en voz alta.";
      return;
    }
    const ejecucion = ++vistaPrevia;
    synth.cancel();
    window.__arexTtsPreviewUtterance = null;
    window.dispatchEvent(new CustomEvent("arex-tts-cancel"));
    const voces = await esperarVoces();
    if (ejecucion !== vistaPrevia) return;
    actualizarVoces();
    const utterance = new SpeechSynthesisUtterance("Hola, soy Arex. Así sonaría mi voz leyendo tus indicadores de compras.");
    utterance.lang = vozActual?.lang || idioma;
    utterance.voice = vozActual || null;
    utterance.rate = Number(data.velocidad) || 1;
    utterance.pitch = Number(data.tono) || 1;
    utterance.volume = Number.isFinite(Number(data.volumen)) ? Number(data.volumen) : 1;
    window.__arexTtsPreviewUtterance = utterance;
    utterance.onend = utterance.onerror = () => {
      if (window.__arexTtsPreviewUtterance === utterance) window.__arexTtsPreviewUtterance = null;
    };
    synth.speak(utterance);
  });
  root.querySelector("#probar-microfono").addEventListener("click", async () => {
    resultadoMicrofono.textContent = "Solicitando permiso de micrófono…";
    if (!window.isSecureContext) {
      resultadoMicrofono.textContent = "Abre la app con HTTPS o desde localhost; por IP de red local Chrome no permite el micrófono.";
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      resultadoMicrofono.textContent = "Este navegador no permite acceder al micrófono desde esta página.";
      return;
    }
    try {
      const flujo = await navigator.mediaDevices.getUserMedia({ audio: true });
      flujo.getTracks().forEach(pista => pista.stop());
      resultadoMicrofono.textContent = "Micrófono detectado y permiso concedido.";
      await mostrarDiagnostico();
    } catch (error) {
      if (error.name === "NotAllowedError" || error.name === "PermissionDeniedError") {
        resultadoMicrofono.textContent = "Chrome bloqueó el micrófono. Haz clic en el candado junto a la URL → Configuración del sitio → Micrófono → Permitir, y recarga.";
      } else if (error.name === "NotFoundError" || error.name === "DevicesNotFoundError") {
        resultadoMicrofono.textContent = "No se detectó un micrófono. Conecta uno y vuelve a probar.";
      } else if (error.name === "NotReadableError" || error.name === "TrackStartError") {
        resultadoMicrofono.textContent = "El micrófono está en uso por otra aplicación. Ciérrala y vuelve a probar.";
      } else {
        resultadoMicrofono.textContent = "No se pudo abrir el micrófono. Revisa el permiso del sitio y vuelve a intentarlo.";
      }
    }
  });
  root.querySelector("#actualizar").addEventListener("click", async () => {
    actualizarVoces();
    await mostrarDiagnostico();
  });

  if (!synth || typeof SpeechSynthesisUtterance === "undefined") {
    aviso.textContent = "Este navegador no admite speechSynthesis; la entrada de texto y el micrófono siguen disponibles.";
    selector.disabled = true;
    root.querySelector("#probar-voz").disabled = true;
  }
  actualizarVoces();
  mostrarDiagnostico();
  const tiempoVoces = setTimeout(() => actualizarVoces(true), 1200);
  limpieza.push(() => clearTimeout(tiempoVoces));
  return () => limpieza.forEach(fn => fn());
}