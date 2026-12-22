'use strict';

// Decorate the existing accessible task buttons; the chat engine owns status, clicks and replay.
(() => {
  const layout = [
    [],
    [[50,16]],
    [[50,16],[50,84]],
    [[50,15],[18,76],[82,76]],
    [[22,20],[78,20],[22,80],[78,80]],
    [[50,14],[15,40],[85,40],[25,82],[75,82]],
    [[24,17],[76,17],[15,50],[85,50],[24,83],[76,83]]
  ];
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = (tag, attrs) => {
    const el = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    return el;
  };
  window.renderConstellation = () => {
    const network = document.querySelector('#taskMap .network');
    if (!network || network.querySelector('.el-lines')) return;
    const nodes = [...network.querySelectorAll('.tree > button.node')];
    const positions = layout[nodes.length];
    if (!positions?.length) return;

    const lead = network.querySelector('.root-node');
    lead.title = lead.querySelector('small').textContent;
    const lines = svg('svg', {
      class: 'el-lines', 'aria-hidden':'true', viewBox:'0 0 100 100', preserveAspectRatio:'none'
    });
    const linked = !!network.querySelector('.tree.linked');
    nodes.forEach((node, i) => {
      const [x, y] = positions[i];
      node.style.setProperty('--el-x', x + '%');
      node.style.setProperty('--el-y', y + '%');
      const wire = svg('g', {class: 'el-wire ' + [...node.classList].filter(k => k !== 'node').join(' ')});
      const d = 'M 50 50 Q 50 ' + y + ' ' + x + ' ' + y;
      wire.append(svg('path',{d}));
      wire.append(svg('path',{d,class:'el-run'}));
      if (linked && node.classList.contains('off')) node.dataset.idle = '';
      node.addEventListener('pointerenter', () => wire.classList.add('traced'));
      node.addEventListener('pointerleave', () => wire.classList.remove('traced'));
      node.addEventListener('focus', () => wire.classList.add('traced'));
      node.addEventListener('blur', () => wire.classList.remove('traced'));
      lines.append(wire);
    });
    network.prepend(lines);
    network.classList.add('el-orbit');
  };
})();
