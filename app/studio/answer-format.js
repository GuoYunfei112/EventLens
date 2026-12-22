'use strict';

// A text-only Markdown subset. The model supplies no HTML, URLs or attributes.
function formatAssistantAnswer(value) {
  const entities = {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'};
  const escape = s => s.replace(/[&<>"']/g, c => entities[c]);
  const symbols = {
    alpha:'α', beta:'β', gamma:'γ', delta:'δ', Delta:'Δ', epsilon:'ε', varepsilon:'ε',
    theta:'θ', lambda:'λ', mu:'μ', sigma:'σ', tau:'τ', rho:'ρ', pi:'π', phi:'φ',
    sum:'∑', prod:'∏', le:'≤', leq:'≤', ge:'≥', geq:'≥', approx:'≈', ne:'≠', neq:'≠',
    times:'×', cdot:'·', div:'÷', pm:'±', infty:'∞', to:'→', rightarrow:'→',
    left:'', right:'', quad:' ', qquad:'  ', log:'log', ln:'ln', exp:'exp'
  };
  function math(raw, block=false) {
    let text = raw.trim().replace(/\\([a-zA-Z]+)/g, (token, name) =>
      Object.hasOwn(symbols, name) ? symbols[name] : token
    ).replace(/\\([%_#&])/g, '$1').replace(/\\[,;: ]/g, ' ');
    // Reduce only familiar commands. Keep any unsupported notation visible.
    for (let k=0; k<3; k++) {
      text = text.replace(/\\(?:text|mathrm|operatorname|mathbf)\{([^{}]*)\}/g, '$1')
        .replace(/\\(?:d?frac)\{([^{}]+)\}\{([^{}]+)\}/g, '($1) / ($2)')
        .replace(/\\sqrt\{([^{}]+)\}/g, '√($1)')
        .replace(/\\(bar|hat)\{([^{}])\}/g, (_, op, x) => x + (op==='bar' ? '\u0305' : '\u0302'));
    }
    let out='', pos=0;
    for (const m of text.matchAll(/([_^])(?:\{([^{}]+)\}|([a-zA-Z0-9α-ωΑ-Ω]))/g)) {
      const tag = m[1]==='_' ? 'sub' : 'sup';
      out += escape(text.slice(pos,m.index)) + '<'+tag+'>'+escape(m[2]||m[3])+'</'+tag+'>';
      pos = m.index + m[0].length;
    }
    const wrapper = block ? 'div' : 'span';
    return '<'+wrapper+' class="answer-math">'+out+escape(text.slice(pos))+'</'+wrapper+'>';
  }

  function inline(s, depth=0) {
    if (depth > 4) return escape(s);
    const token = /`([^`]+)`|\\\((.+?)\\\)|\\\[(.+?)\\\]|\$\$(.+?)\$\$|\$([^$\n]+)\$|\\([*~\[\]`])|!\[([^\]]*)\]\([^)]*\)|\[([^\]]+)\]\([^)]*\)|\*\*(.+?)\*\*|__(.+?)__|\*([^\s*](?:[^*]*?[^\s*])?)\*/g;
    let out='', pos=0;
    for (const m of s.matchAll(token)) {
      out += escape(s.slice(pos,m.index));
      if (m[1]) out += '<code>'+escape(m[1])+'</code>';
      else if (m[2]||m[3]||m[4]||m[5]) out += math(m[2]||m[3]||m[4]||m[5]);
      else if (m[6]!==undefined || m[7]!==undefined || m[8]) out += escape(m[6]||m[7]||m[8]||'');
      else if (m[9]||m[10]) out += '<strong>'+inline(m[9]||m[10],depth+1)+'</strong>';
      else out += '<em>'+inline(m[11],depth+1)+'</em>';
      pos = m.index + m[0].length;
    }
    return out+escape(s.slice(pos));
  }

  const bullet = /^( *)(?:[-*+•] +|(\d{1,4})(?:[.)] +|[、．）] *))(.+)$/;
  const fence = /^(~~~|```)/;
  const heading = /^(#{1,6})\s+(.+)/;
  const rule = /^(?:-{3,}|\*{3,}|_{3,})$/;
  const display = /^(?:\$\$|\\\[)/;
  const cells = row => row.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).map(s=>s.trim().replace(/\\\|/g,'|'));
  function isTable(lines,i) {
    if (!lines[i].includes('|') || !lines[i+1]?.includes('|')) return false;
    const separator = cells(lines[i+1]);
    return separator.length === cells(lines[i]).length && separator.every(s=>/^:?-{2,}:?$/.test(s));
  }

  function blocks(lines,depth=0) {
    if (depth > 6) return escape(lines.join('\n')).replace(/\n/g,'<br>');
    let i=0, out='';
    while (i < lines.length) {
      const s=lines[i].trim(), marker=lines[i].match(bullet), h=s.match(heading);
      if (!s) {i++;continue}
      if (fence.test(s)) {
        const delim=s.slice(0,3), start=++i;
        while (i<lines.length && !lines[i].trim().startsWith(delim)) i++;
        out+='<pre><code>'+escape(lines.slice(start,i).join('\n'))+'</code></pre>';
        i++;
      } else if (display.test(s)) {
        const end=s.startsWith('$$')?'$$':'\\]';
        let expr=s.slice(2);
        i++;
        while (!expr.includes(end) && i<lines.length && lines[i].trim()) expr+=' '+lines[i++].trim();
        const stop=expr.indexOf(end);
        out+=math(stop<0?expr:expr.slice(0,stop),true);
        if (stop>=0 && expr.slice(stop+2).trim()) out+='<p>'+inline(expr.slice(stop+2).trim())+'</p>';
      } else if (h) {
        const tag=h[1].length<=2?'h3':'h4';
        out+='<'+tag+'>'+inline(h[2])+'</'+tag+'>';
        i++;
      } else if (rule.test(s)) {
        out+='<hr>';i++;
      } else if (/^> /.test(s)) {
        const quote=[];
        while (i<lines.length && /^> /.test(lines[i].trim())) quote.push(lines[i++].trim().slice(2));
        out+='<blockquote>'+blocks(quote,depth+1)+'</blockquote>';
      } else if (isTable(lines,i)) {
        const header=cells(lines[i]);
        out+='<div class="answer-table"><table><thead><tr>'+header.map(v=>'<th>'+inline(v)+'</th>').join('')+'</tr></thead><tbody>';
        i+=2;
        while (i<lines.length && lines[i].includes('|')) {
          const row=cells(lines[i++]);
          out+='<tr>'+row.map(v=>'<td>'+inline(v)+'</td>').join('')+'</tr>';
        }
        out+='</tbody></table></div>';
      } else if (marker) {
        const indent=marker[1].length, ordered=!!marker[2], tag=ordered?'ol':'ul';
        out+='<'+tag+(ordered && +marker[2]!==1?' start="'+Number(marker[2])+'"':'')+'>';
        while (i<lines.length) {
          const item=lines[i].match(bullet);
          if (!item || item[1].length!==indent || !!item[2]!==ordered) break;
          i++;
          const nested=[];
          while (i<lines.length) {
            if (!lines[i].trim()) {i++;continue}
            if (lines[i].search(/\S/)<=indent) break;
            nested.push(lines[i++].slice(indent+1));
          }
          out+='<li>'+inline(item[3])+(nested.length?blocks(nested,depth+1):'')+'</li>';
        }
        out+='</'+tag+'>';
      } else {
        const paragraph=[inline(s)];
        i++;
        while (i<lines.length) {
          const row=lines[i].trim();
          if (!row || heading.test(row) || fence.test(row) || rule.test(row) || bullet.test(row)
             || /^> /.test(row) || display.test(row) || isTable(lines,i)) break;
          paragraph.push(inline(row)); i++;
        }
        out+='<p>'+paragraph.join('<br>')+'</p>';
      }
    }
    return out;
  }
  const lines=String(value??'').replace(/\r\n?/g,'\n').replace(/\t/g,'    ').split('\n');
  return '<div class="formatted-answer">'+blocks(lines)+'</div>';
}
