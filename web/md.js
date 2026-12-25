/* 步衡 · 轻量 Markdown 渲染器（零依赖，离线可用，输出已转义） */
(function (global) {
  'use strict';
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c];
    });
  }
  function inline(s) {
    var codes = [];
    s = String(s == null ? '' : s).replace(/`([^`]+)`/g, function (_, c) {
      codes.push('<code>' + esc(c) + '</code>');
      return '\u0000' + (codes.length - 1) + '\u0000';
    });
    s = esc(s);
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (all, t, u) {
      return /^(https?:|mailto:|\/|\.\/|\.\.\/)/i.test(u)
        ? '<a href="' + u.replace(/"/g, '%22') + '" target="_blank" rel="noopener">' + t + '</a>'
        : t;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
    return s.replace(/\u0000(\d+)\u0000/g, function (_, i) { return codes[+i]; });
  }
  function splitRow(line) {
    var s = line.trim().replace(/^\|/, '').replace(/\|$/, '');
    var out = [], cur = '';
    for (var i = 0; i < s.length; i++) {
      if (s[i] === '\\' && s[i + 1] === '|') { cur += '|'; i++; }
      else if (s[i] === '|') { out.push(cur.trim()); cur = ''; }
      else cur += s[i];
    }
    out.push(cur.trim());
    return out;
  }
  function alignOf(s) {
    var t = s.trim();
    if (!/^:?-+:?$/.test(t)) return '';
    if (t[0] === ':' && t[t.length - 1] === ':') return 'center';
    return t[t.length - 1] === ':' ? 'right' : 'left';
  }
  function isRule(line) {
    return /^\s*([-*_])\s*\1\s*\1[\s\1]*$/.test(line);
  }
  function render(src) {
    var lines = String(src || '').replace(/\r\n?/g, '\n').split('\n');
    var out = [], i = 0, m;
    while (i < lines.length) {
      var line = lines[i];
      if (/^\s*$/.test(line)) { i++; continue; }
      if (/^\s*```/.test(line)) {
        var buf = [];
        i++;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) buf.push(lines[i++]);
        i++;
        out.push('<pre class="md-code"><code>' + esc(buf.join('\n')) + '</code></pre>');
        continue;
      }
      if (isRule(line)) { out.push('<hr>'); i++; continue; }
      m = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
      if (m) {
        var lv = m[1].length;
        out.push('<h' + lv + '>' + inline(m[2]) + '</h' + lv + '>');
        i++; continue;
      }
      if (/^\s*>\s?/.test(line)) {
        var q = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          q.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        out.push('<blockquote>' + render(q.join('\n')) + '</blockquote>');
        continue;
      }
      if (/^\s*\|/.test(line) && i + 1 < lines.length && /-/.test(lines[i + 1]) &&
          /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1])) {
        var head = splitRow(line);
        var aligns = splitRow(lines[i + 1]).map(alignOf);
        i += 2;
        var rows = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) { rows.push(splitRow(lines[i])); i++; }
        var th = head.map(function (c, j) {
          return '<th' + (aligns[j] ? ' style="text-align:' + aligns[j] + '"' : '') + '>' + inline(c) + '</th>';
        }).join('');
        var tb = rows.map(function (r) {
          return '<tr>' + head.map(function (_, j) {
            return '<td' + (aligns[j] ? ' style="text-align:' + aligns[j] + '"' : '') + '>' + inline(r[j] || '') + '</td>';
          }).join('') + '</tr>';
        }).join('');
        out.push('<div class="md-table-wrap"><table><thead><tr>' + th + '</tr></thead><tbody>' + tb + '</tbody></table></div>');
        continue;
      }
      var lm = line.match(/^(\s*)([-*+]|\d+\.)\s+(.*)$/);
      if (lm) {
        var ordered = /\d+\./.test(lm[2]), base = lm[1].length, items = [];
        while (i < lines.length) {
          var x = lines[i].match(/^(\s*)([-*+]|\d+\.)\s+(.*)$/);
          if (!x || x[1].length !== base || (/\d+\./.test(x[2]) !== ordered)) break;
          var txt = x[3];
          i++;
          while (i < lines.length && /^\s{2,}\S/.test(lines[i]) &&
                 !/^(\s*)([-*+]|\d+\.)\s+/.test(lines[i])) { txt += ' ' + lines[i].trim(); i++; }
          items.push('<li>' + inline(txt) + '</li>');
        }
        var tag = ordered ? 'ol' : 'ul';
        out.push('<' + tag + '>' + items.join('') + '</' + tag + '>');
        continue;
      }
      var para = [line];
      i++;
      while (i < lines.length && !/^\s*$/.test(lines[i]) &&
             !/^\s*(#{1,6}\s|>|[-*+]\s|\d+\.\s|\||```)/.test(lines[i]) && !isRule(lines[i])) {
        para.push(lines[i]); i++;
      }
      out.push('<p>' + inline(para.join('\n')).replace(/\n/g, '<br>') + '</p>');
    }
    return out.join('\n');
  }
  global.BUHENG_MD = {render: render, inline: inline, esc: esc};
})(window);
