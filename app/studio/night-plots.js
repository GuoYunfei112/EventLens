'use strict';

// Plotly mutates traces. Preserve the original for theme changes and printing.
(() => {
  const root = document.documentElement;
  const originals = new WeakMap();
  const print = matchMedia('print');
  const theme = () => print.matches ? 'print' : root.dataset.scene;
  const tones = {
    night: {
      '#526586':'#83adff', '#7296a9':'#709ce4', '#838d9c':'#abb8cc', '#8596ab':'#a7b7c9',
      '#a66677':'#ff948a', '#817b85':'#899ab5', '#fff':'#0e1929', white:'#0e1929'
    },
    day: {
      '#526586':'#8392aa', '#7296a9':'#8ba0bf', '#a66677':'#c86178'
    }
  };
  function screenFigure(traces, layout, id, scene) {
    const dark = scene === 'night';
    const css = getComputedStyle(root);
    const first = css.getPropertyValue('--plot-a').trim();
    const second = css.getPropertyValue('--plot-b').trim();
    // Radar and analogue paths encode return direction, not index identity.
    const bySign = !dark && (id === 'scanChart' || id === 'analogChart');
    const colors = {...tones[scene], '#a52c4e':bySign ? second : first, '#0b887e':bySign ? first : second};
    const tone = value => colors[value] || value;
    layout.font.color = dark ? '#cfdeef' : '#344054';
    layout.hoverlabel = {
      bgcolor: dark ? '#162a41' : '#fff', bordercolor: dark ? '#46617b' : '#cbd4e0',
      font: {size: 13, color: dark ? '#edf6ff' : '#212a39'}
    };
    for (const axis of [layout.xaxis, layout.yaxis]) {
      axis.tickfont = {...axis.tickfont, color: css.getPropertyValue('--plot-label').trim()};
      axis.gridcolor = dark ? 'rgba(150,183,221,0.14)' : '#e6ebf1';
      axis.zerolinecolor = dark ? '#50647c' : '#afbdcd';
      axis.spikecolor = dark ? '#7894ac' : '#7789a3';
    }
    for (const shape of layout.shapes || []) {
      if (shape.line) shape.line.color = id === 'distribution' && !dark ? second : tone(shape.line.color);
    }
    for (const a of layout.annotations || []) {
      a.font = {...a.font, color: dark ? '#ff9e93' : second};
      a.bgcolor = dark ? '#36212e' : '#fcedf0';
      a.borderpad = 4;
    }
    for (const t of traces) {
      if (t.line?.color) t.line.color = tone(t.line.color);
      const m = t.marker;
      if (m?.color) m.color = Array.isArray(m.color) ? m.color.map(tone) : tone(m.color);
      if (m?.line) m.line.color = tone(m.line.color);
      if (id === 'mainChart' && t.fill === 'tozeroy') {
        const rgb = t.line.color.slice(1).match(/../g).map(pair => parseInt(pair, 16)).join(',');
        t.fillcolor = 'rgba(' + rgb + ',.09)';
        t.fillgradient = {
          type: 'vertical',
          colorscale: [[0, 'rgba(' + rgb + ',.015)'], [1, 'rgba(' + rgb + ',.21)']]
        };
      }
      if (id === 'scanChart' && m?.line) m.line.width = 1.75;
    }
  }

  function draw(el, first) {
    const saved = originals.get(el);
    const {traces, layout} = structuredClone(saved.figure);
    saved.theme = theme();
    if (saved.theme !== 'print') screenFigure(traces, layout, el.id, saved.theme);
    // react preserves the radar chart's click handler and the current cursor.
    return first ? Plotly.newPlot(el, traces, layout, saved.options)
                 : Plotly.react(el, traces, layout, saved.options);
  }

  window.renderEventPlot = (el, traces, layout, options) => {
    originals.set(el, {figure: {traces, layout}, options});
    return draw(el, true);
  };
  function repaint() {
    const desired = theme();
    for (const el of document.querySelectorAll('.js-plotly-plot')) {
      const saved = originals.get(el);
      if (saved && saved.theme !== desired && el.data) draw(el, false);
    }
  }
  new MutationObserver(repaint).observe(root, {
    attributes: true, attributeFilter: ['data-scene']
  });
  print.addEventListener('change', repaint);
})();
