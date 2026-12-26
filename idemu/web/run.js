'use strict';
/* IDEmu – tela "Execução": display do carro, entrada por teclado, roda do mouse e toque. */
(function (IDE) {
  const { h, ic, api, post, toast, toastErr } = IDE;
  const DISP_W = 1440, DISP_H = 540;
  const KEYMAP = { m: 1, b: 2, o: 3, c: 4, r: 5, t: 6, n: 7 };
  const STATE_TXT = { stopped: ['Parado', 'muted'], booting: ['Iniciando', 'info'], running: ['Em execução', 'live'], error: ['Erro', 'danger'] };

  /* ====================================================================== view */
  function mount(root, routeId) {
    const R = { status: null, lastSeq: -1, haveImage: false, prevState: null };
    const dead = () => R.dead;
    let environment = routeId || IDE.state.running;
    function scoped(path) {
      if (!environment) return path;
      return path + (path.includes('?') ? '&' : '?') + 'env=' + encodeURIComponent(environment);
    }

    /* ---------- DOM ---------- */
    const barEnv = h('div', { class: 'rb-env' }), barState = h('span'), barUp = h('span', { class: 'rb-stat' }), barFps = h('span', { class: 'rb-stat' });
    const stopBtn = h('button', { class: 'btn danger-o', type: 'button' }, ic('stop', 16), 'Parar');
    const codingLink = h('a', { class: 'btn', href: environment ? '#/coding/' + environment : '#/coding' }, ic('gear', 16), 'Coding');
    const environmentsLink = h('a', { class: 'btn', href: '#/ambientes' }, ic('layers', 16), 'Ambientes');
    const bar = h('div', { class: 'run-bar card' }, barEnv, barState, barUp, barFps, h('div', { class: 'spacer' }), environmentsLink, codingLink, stopBtn);
    const bootNote = h('span');
    const bootStep = h('span', { class: 'boot-step' }), bootPct = h('b'), bootBar = h('i'), bootEl = h('span', { class: 'muted small' });
    const boot = h('div', { class: 'boot card hidden' },
      h('div', { class: 'boot-top' }, h('div', { class: 'spinner' }), h('div', { class: 'boot-t' }, h('div', { class: 'boot-h' }, 'Iniciando o sistema do carro…'), bootStep), bootPct),
      h('div', { class: 'bar big' }, bootBar),
      h('div', { class: 'boot-foot muted small' }, bootNote, bootEl));
    const errBox = h('div', { class: 'note danger hidden' });

    const dispSize = h('span', { class: 'muted small' }, IDE.t('{w} × {h} · clique na tela para tocar', { w: DISP_W, h: DISP_H }));
    const img = h('canvas', { class: 'screen', width: DISP_W, height: DISP_H, role: 'img', 'aria-label': 'Display do carro' });
    img.style.display = 'none';
    const ripple = h('div', { class: 'ripple' });
    const ovIcon = h('div', { class: 'ov-ico' });
    const ovTxt = h('div', { class: 'ov-txt' }), ovSub = h('div', { class: 'ov-sub' });
    const ovBtn = h('a', { class: 'btn', href: '#/ambientes' }, 'Ir para Ambientes');
    const overlay = h('div', { class: 'overlay' }, ovIcon, ovTxt, ovSub, ovBtn);
    const dispWrap = h('div', { class: 'display-wrap', title: 'Clique para tocar na tela' }, img, overlay, ripple);
    const grid = h('div', { class: 'screen-only' }, dispWrap);
    root.appendChild(h('div', { class: 'page wide run-page' }, bar, boot, errBox, grid, dispSize));

    /* ---------- entrada (fila serializada para manter a ordem) ---------- */
    let q = Promise.resolve(), queuedTurn = null;
    const isCic = () => R.status?.kind === 'cic' || IDE.envById(environment)?.kind === 'cic';
    function send(path, body) {
      const st = R.status && R.status.state;
      if (st && st !== 'running') { toast(st === 'booting' ? 'Aguarde: o sistema ainda está iniciando.' : 'O emulador não está em execução.', 'info'); return; }
      const target = scoped(path);
      // A direction reversal, tilt or key is a barrier. Merge only unsent
      // same-direction turns for this CIC and stay within VirtualZBE's limit.
      const turn = isCic() && path === '/api/input/rotor';
      if (turn && queuedTurn && queuedTurn.delta * body.delta > 0 &&
          Math.abs(queuedTurn.delta + body.delta) <= 20) {
        queuedTurn.delta += body.delta;
        return;
      }
      queuedTurn = turn ? body : null;
      q = q.then(() => {
        if (queuedTurn === body) queuedTurn = null;
        return api(target, { body }).catch((e) => { if (!dead()) toastErr(e); });
      });
    }
    let rotorPend = 0, rotorT = null;
    function flushRotor() { clearTimeout(rotorT); rotorT = null; const d = rotorPend; rotorPend = 0; if (d) send('/api/input/rotor', { delta: d }); }
    const sendKey = (code, val) => { flushRotor(); send('/api/input/key', { code, val }); };
    const sendTilt = (dir) => { flushRotor(); send('/api/input/tilt', { dir }); };
    function sendRotor(n) {
      if (!n) return;
      if (isCic()) {
        if (!Number.isSafeInteger(n)) return;
        while (n) {
          const delta = Math.max(-20, Math.min(20, n));
          send('/api/input/rotor', { delta });
          n -= delta;
        }
        return;
      }
      rotorPend += n;
      if (rotorT) return;
      rotorT = setTimeout(flushRotor, 35);
    }
    const rotorStep = sendRotor, tilt = sendTilt;
    let pressed = false;
    function pressDown() { if (!pressed) { pressed = true; sendKey(8, 1); } }
    function pressUp() { if (pressed) { pressed = false; sendKey(8, 0); } }
    let wheelAcc = 0, lastWheel = 0;
    dispWrap.addEventListener('wheel', (event) => {
      if (!R.haveImage || !event.deltaY) return;
      event.preventDefault();
      if (isCic()) {
        const now = performance.now();
        const dy = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 120 : 1);
        if (now - lastWheel > 180 || wheelAcc * dy < 0) wheelAcc = 0;
        lastWheel = now;
        if (Math.abs(dy) >= 50) { wheelAcc = 0; rotorStep(Math.sign(dy)); return; }
        wheelAcc += dy;
        const steps = Math.trunc(wheelAcc / 40);
        if (steps) { wheelAcc -= steps * 40; rotorStep(steps); }
        return;
      }
      rotorStep(Math.sign(event.deltaY));
    }, { passive: false });

    // clique no display
    function dispCoords(e) {
      const r = img.getBoundingClientRect();
      const W = img.width, H = img.height, x = Math.round((e.clientX - r.left) / r.width * W), y = Math.round((e.clientY - r.top) / r.height * H);
      return { x: Math.max(0, Math.min(W - 1, x)), y: Math.max(0, Math.min(H - 1, y)) };
    }
    let touch = null;
    dispWrap.addEventListener('pointerdown', (e) => {
      if (isCic() || e.button !== 0 || !R.haveImage) return;
      const p = dispCoords(e); touch = p;
      dispWrap.setPointerCapture(e.pointerId); e.preventDefault();
      const wr = dispWrap.getBoundingClientRect();
      ripple.style.left = (e.clientX - wr.left) + 'px'; ripple.style.top = (e.clientY - wr.top) + 'px';
      ripple.classList.remove('go'); void ripple.offsetWidth; ripple.classList.add('go');
      flushRotor(); send('/api/input/click', { x: p.x, y: p.y, down: true });
    });
    const touchEnd = (e) => {
      if (!touch) return;
      const p = e.type === 'pointercancel' ? touch : dispCoords(e); touch = null;
      send('/api/input/click', { x: p.x, y: p.y, down: false });
    };
    dispWrap.addEventListener('pointerup', touchEnd); dispWrap.addEventListener('pointercancel', touchEnd);
    let lastMove = 0;
    dispWrap.addEventListener('pointermove', (e) => {       // arrastar: NBT Evo e MGU22
      if (!touch) return;
      const now = performance.now(); if (now - lastMove < 40) return; lastMove = now;
      const p = dispCoords(e); send('/api/input/click', { x: p.x, y: p.y, down: true, move: true });
    });

    /* ---------- teclado ---------- */
    const heldKeys = new Set();
    function onKeyDown(e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (IDE.isTyping(e.target) || document.querySelector('.backdrop')) return;
      // teclas num controle focado pelo teclado (abas, <summary> dos grupos do CAN, links) são dele, não do controlador iDrive
      const tgt = e.target, ctl = tgt && tgt !== document.body && tgt.matches && tgt.matches('button, a, summary, [role="tab"], [tabindex]:not([tabindex="-1"])');
      if (ctl && tgt.matches(':focus-visible') && tgt.closest('.run-bar')) return;     // depois de um clique com o mouse as setas continuam girando o rotor
      const k = e.key, onBtn = ctl && tgt.matches(':focus-visible');
      if (k === 'ArrowLeft' || k === 'ArrowRight') {
        e.preventDefault();
        if (e.shiftKey) tilt(k === 'ArrowLeft' ? 'left' : 'right'); else rotorStep(k === 'ArrowLeft' ? -1 : 1);
      } else if (k === 'ArrowUp' || k === 'ArrowDown') {
        e.preventDefault(); tilt(k === 'ArrowUp' ? 'up' : 'down');
      } else if (k === 'Enter' || k === ' ') {
        if (onBtn) return;
        e.preventDefault(); if (!e.repeat) { heldKeys.add(k); pressDown(); }
      } else if (KEYMAP[k.toLowerCase()] && !e.shiftKey) {
        e.preventDefault();
        const code = KEYMAP[k.toLowerCase()];
        if (!e.repeat) { heldKeys.add(k.toLowerCase()); sendKey(code, 1); }
      }
    }
    function onKeyUp(e) {
      const k = e.key;
      if (k === 'Enter' || k === ' ') { if (heldKeys.delete(k)) { e.preventDefault(); pressUp(); } return; }
      const lk = k.toLowerCase();
      if (KEYMAP[lk] && heldKeys.delete(lk)) { const code = KEYMAP[lk]; sendKey(code, 0); }
    }
    document.addEventListener('keydown', onKeyDown); document.addEventListener('keyup', onKeyUp);
    const onBlur = () => { heldKeys.forEach((k) => { if (k === 'Enter' || k === ' ') pressUp(); else { const c = KEYMAP[k]; if (c) { sendKey(c, 0); } } }); heldKeys.clear(); };
    window.addEventListener('blur', onBlur);
    function onVisibility() {
      if (document.hidden && isCic()) { onBlur(); pressUp(); wheelAcc = 0; }
    }
    document.addEventListener('visibilitychange', onVisibility);

    /* ---------- parar ---------- */
    stopBtn.addEventListener('click', async () => {
      const env = R.status && R.status.env ? IDE.envById(R.status.env) : null;
      if (!await IDE.confirm({ title: 'Parar o emulador', message: env ? IDE.t('Parar "{name}"? O estado do sistema convidado será perdido.', { name: env.name }) : 'Parar o emulador? O estado do sistema convidado será perdido.', confirmLabel: 'Parar', danger: true, icon: 'stop' })) return;
      const id = environment;
      await IDE.busy(stopBtn, async () => {
        try { await post('/api/env/' + id + '/stop'); toast('Emulador parado.', 'success'); await IDE.refreshState().catch(() => {}); IDE.go('ambientes'); } catch (e) { toastErr(e); }
      });
    });

    /* ---------- status & quadros ---------- */
    function setOverlay(kind, txt, sub) {
      overlay.className = 'overlay ' + kind;
      overlay.style.display = kind === 'none' ? 'none' : '';
      IDE.clear(ovIcon);
      if (kind === 'wait') ovIcon.appendChild(h('div', { class: 'spinner lg' }));
      else if (kind === 'off') ovIcon.appendChild(ic('power', 40));
      ovTxt.textContent = IDE.t(txt || ''); ovSub.textContent = IDE.t(sub || ''); ovBtn.hidden = kind !== 'off';
    }
    function applyStatus(s) {
      R.status = s;
      if (!environment && s.env) {
        environment = s.env;
        codingLink.href = '#/coding/' + environment;
      }
      if (s.disp && s.disp[0] && !R.haveImage && dispWrap.dataset.disp !== String(s.disp)) {
        dispWrap.dataset.disp = String(s.disp); dispWrap.style.setProperty('--ar', String(s.disp[0] / s.disp[1]));
        dispSize.textContent = IDE.t('{w} × {h} · clique na tela para tocar', { w: s.disp[0], h: s.disp[1] });
      }
      const mgu = !!s.kind;     // MGU22: sem CAN, GPS, mapa, SSH, V850 nem editor de codificação por enquanto
      codingLink.style.display = s.kind === 'cic' ? 'none' : '';
      if (s.kind === 'cic' && img.width) dispSize.textContent = IDE.t('{w} × {h} · sem tela de toque (use o teclado)', { w: img.width, h: img.height });      // o MGU18 tem o editor de codificação
      bootNote.textContent = IDE.t(s.kind === 'cic' ? 'O boot do CIC leva cerca de 1 minuto (emulação SH-4 sem aceleração).' : s.kind === 'mgu7' ? 'O primeiro boot do MGU18 leva cerca de 2 minutos (emulação x86 sem aceleração); os seguintes, cerca de 1 segundo.' : mgu ? 'O boot do MGU22 leva cerca de 1 minuto.' : 'O primeiro boot leva cerca de 45 segundos; os seguintes, cerca de 1 segundo.') + ' ';
      const env = s.env ? IDE.envById(s.env) : null;
      const envSig = env ? env.id + '|' + env.name + '|' + env.chassis : String(s.env);
      if (barEnv.dataset.sig !== envSig) {           // o status chega 4 vezes por segundo no boot: só refaz o cabeçalho quando o ambiente muda
        barEnv.dataset.sig = envSig; IDE.clear(barEnv);
        IDE.add(barEnv, ic('car', 20), h('span', null, env ? IDE.raw(env.name) : (s.env || 'Nenhum ambiente')), env ? h('span', { class: 'muted small' }, IDE.raw([env.chassis, IDE.brandName(env.brand)].join(' · '))) : null);
      }
      const [t, k] = STATE_TXT[s.state] || [s.state, 'muted'];
      barState.className = 'badge ' + k; barState.textContent = IDE.t(t);
      barUp.textContent = s.state === 'stopped' ? '' : IDE.t('Tempo ligado {t}', { t: IDE.fmtDur(s.uptime_s) });
      barFps.textContent = s.state === 'running' && s.fps != null ? IDE.t('{fps} quadros/s', { fps: IDE.fmtNum(s.fps, 1) }) : '';
      stopBtn.hidden = s.state === 'stopped';
      // boot
      const booting = s.state === 'booting';
      boot.classList.toggle('hidden', !booting);
      if (booting) {
        bootStep.textContent = IDE.t(s.boot_step || 'Iniciando…');
        const p = Math.max(0, Math.min(100, Number(s.boot_pct) || 0));
        bootBar.style.width = p + '%'; bootPct.textContent = p + '%';
        bootEl.textContent = IDE.t('Decorrido: {t}.', { t: IDE.fmtDur(s.uptime_s) });
      }
      if (s.error) { errBox.className = 'note danger'; IDE.clear(errBox); IDE.add(errBox, ic('alert', 16), h('span', null, s.error)); } else errBox.className = 'note danger hidden';
      if (s.kind === 'cic' && (s.cic_rotary_warning || s.cic_hmi_shutdown)) {
        barState.textContent = IDE.t(s.cic_hmi_shutdown
          ? 'CIC desligado · último quadro' : 'Aguardando o controlador iDrive');
      }
      grid.classList.toggle('inactive', s.state === 'stopped');
      // overlay do display
      if (s.state === 'stopped') { R.haveImage = false; img.style.display = 'none'; R.lastSeq = -1; setOverlay('off', 'Nenhum ambiente em execução', 'Inicie um ambiente na tela Ambientes.'); }
      else if (s.state === 'error' && !R.haveImage) setOverlay('off', 'O emulador encontrou um erro', s.error || 'Consulte os logs do ambiente para detalhes.');
      else if (!R.haveImage) setOverlay('wait', 'Aguardando imagem…', booting ? 'O display aparece assim que o sistema desenhar o primeiro quadro.' : '');
      // quadro novo?
      if (R.prevState === 'booting' && s.state === 'running') toast(s.marks && s.marks.running != null ? IDE.t('Sistema pronto em {s} s.', { s: IDE.fmtNum(s.marks.running, 1) }) : 'Sistema pronto. O display está ativo.', 'success');
      R.prevState = s.state;
    }
    /* quadros: pede sempre o próximo ao servidor (ele segura a resposta até haver um novo), sem acoplar a tela ao laço de status */
    /* WebGL: o quadro (RGB ou RGBA) vai direto para uma textura na GPU, sem laço por pixel em JavaScript. Sem WebGL, cai no canvas 2D. */
    function glPainter(cv) {
      let gl = null;
      try { gl = cv.getContext('webgl', { alpha: false, antialias: false, depth: false, stencil: false, desynchronized: true, powerPreference: 'low-power' }); } catch (e) { gl = null; }
      if (!gl) return null;
      let tex = null, tw = 0, th = 0, tf = 0, lost = false;
      function init() {
        const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
        const p = gl.createProgram();
        gl.attachShader(p, sh(gl.VERTEX_SHADER, 'attribute vec2 p;varying vec2 v;void main(){v=vec2(p.x+1.0,1.0-p.y)*0.5;gl_Position=vec4(p,0.0,1.0);}'));
        gl.attachShader(p, sh(gl.FRAGMENT_SHADER, 'precision mediump float;uniform sampler2D t;varying vec2 v;void main(){gl_FragColor=vec4(texture2D(t,v).rgb,1.0);}'));
        gl.linkProgram(p);
        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) return false;
        gl.useProgram(p);
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
        const loc = gl.getAttribLocation(p, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
        tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
        [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]].forEach(([k, v]) => gl.texParameteri(gl.TEXTURE_2D, k, v));
        gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
        tw = th = tf = 0; return true;
      }
      cv.addEventListener('webglcontextlost', (e) => { e.preventDefault(); lost = true; });
      cv.addEventListener('webglcontextrestored', () => { lost = !init(); });
      if (!init()) return null;
      return function draw(px, w, hh, rgba) {
        if (lost) return;
        const f = rgba ? gl.RGBA : gl.RGB, data = new Uint8Array(px.buffer, px.byteOffset, w * hh * (rgba ? 4 : 3));
        if (w !== tw || hh !== th || f !== tf) { gl.texImage2D(gl.TEXTURE_2D, 0, f, w, hh, 0, f, gl.UNSIGNED_BYTE, data); tw = w; th = hh; tf = f; gl.viewport(0, 0, w, hh); }
        else gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, w, hh, f, gl.UNSIGNED_BYTE, data);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      };
    }
    const glDraw = glPainter(img);
    const ctx2d = glDraw ? null : img.getContext('2d', { alpha: false, desynchronized: true });
    let imgData = null;
    function paint(rgb, w, hh, rgba) {
      if (img.width !== w || img.height !== hh) {
        img.width = w; img.height = hh; imgData = null;
        dispWrap.style.aspectRatio = w + ' / ' + hh; dispWrap.style.setProperty('--ar', String(w / hh)); dispSize.textContent = R.status && R.status.kind === 'cic' ? IDE.t('{w} × {h} · sem tela de toque (use o teclado)', { w, h: hh }) : IDE.t('{w} × {h} · clique na tela para tocar', { w, h: hh });
      }
      if (glDraw) { glDraw(rgb, w, hh, rgba); return; }
      if (rgba) { ctx2d.putImageData(new ImageData(new Uint8ClampedArray(rgb.buffer, rgb.byteOffset, w * hh * 4), w, hh), 0, 0); return; }     // RGBA pronto: sem laço por pixel
      if (!imgData) { imgData = ctx2d.createImageData(w, hh); imgData.data.fill(255); }
      const o = imgData.data, n = w * hh;
      for (let i = 0, a = 0, c = 0; i < n; i++, a += 4, c += 3) { o[a] = rgb[c]; o[a + 1] = rgb[c + 1]; o[a + 2] = rgb[c + 2]; }
      ctx2d.putImageData(imgData, 0, 0);
    }
    async function frameLoop() {
      let since = -1;
      while (!dead()) {
        const st = R.status && R.status.state;
        if (st !== 'running' && st !== 'booting') { since = -1; await new Promise((r) => setTimeout(r, 200)); continue; }
        if (document.hidden) { await new Promise((r) => setTimeout(r, 500)); continue; }       // aba ou janela escondida: não puxa quadros de vários MB à toa
        try {
          const r = await fetch(scoped('/api/run/frame?fmt=rgba&since=' + since), { cache: 'no-store' });
          if (r.status === 200) {
            const seq = Number(r.headers.get('X-Frame-Seq')), w = Number(r.headers.get('X-Frame-W')), hh = Number(r.headers.get('X-Frame-H'));
            const buf = new Uint8Array(await r.arrayBuffer());
            if (dead()) return;
            paint(buf, w, hh, r.headers.get('X-Frame-Fmt') === 'rgba'); since = seq; R.lastSeq = seq;
            if (!R.haveImage) { R.haveImage = true; img.style.display = ''; setOverlay('none'); }
          } else if (r.status !== 204) await new Promise((res) => setTimeout(res, 300));
        } catch (e) { await new Promise((res) => setTimeout(res, 300)); }
      }
    }
    const stopLoop = IDE.loop(async () => {
      let s;
      try { s = await api(scoped('/api/run/status')); } catch (e) { return; }
      if (!dead()) applyStatus(s);
    }, () => (document.hidden ? 2000 : R.status && R.status.state === 'booting' ? 250 : R.status && R.status.state === 'running' ? 700 : 1000));
    setOverlay('wait', 'Conectando…');
    frameLoop();
    const offState = IDE.on('state', () => { if (R.status) applyStatus(R.status); });

    return {
      unmount() {
        R.dead = true; stopLoop(); offState();
        document.removeEventListener('visibilitychange', onVisibility);
        document.removeEventListener('keydown', onKeyDown); document.removeEventListener('keyup', onKeyUp); window.removeEventListener('blur', onBlur);
        onBlur();
      },
    };
  }
  IDE.views.run = { mount };
})(window.IDE);
