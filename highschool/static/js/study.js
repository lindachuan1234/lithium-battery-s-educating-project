// JSON 请求统一处理服务端提示、断网及超时。
async function api(url, data, keepalive = false) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 125000);
  let response;
  try {
    response = await fetch(url, {
      method: data ? 'POST' : 'GET', keepalive, signal: controller.signal,
      headers: {'Content-Type':'application/json', 'X-CSRF-Token':document.querySelector('[name=csrf-token]').content},
      body: data ? JSON.stringify(data) : undefined
    });
  } catch {
    throw new Error('网络连接失败或超时，请稍后重试。');
  } finally {
    clearTimeout(timeout);
  }
  const body = await response.json().catch(() => null);
  if (!response.ok || !body) throw new Error(body?.error || '请求失败，请刷新页面重试。');
  return body;
}

function setupChat() {
  const panel = byId('chat-panel');
  const form = byId('chat-form');
  const list = byId('chat-list');
  const input = byId('chat-input');
  const fab = byId('chat-fab');
  const widget = byId('chat-widget');
  let loaded = false;
  let busy = false;

  function bubble(role, text) {
    const div = document.createElement('div');
    div.className = `bubble ${role}`;
    div.textContent = text;
    list.append(div);
    list.scrollTop = list.scrollHeight;
    return div;
  }
  function pending(value) {
    busy = value;
    form.querySelector('button').disabled = value;
    input.readOnly = value;
  }
  async function toggle(open) {
    const right = widget.offsetLeft + widget.offsetWidth;
    const bottom = widget.offsetTop + widget.offsetHeight;
    panel.hidden = !open;
    fab.setAttribute('aria-expanded', open);
    clamp(right - widget.offsetWidth, bottom - widget.offsetHeight);
    if (!open) return fab.focus();
    if (!loaded && !busy) {
      pending(true);
      list.replaceChildren();
      const wait = bubble('assistant', '正在加载历史消息…');
      try {
        const {history} = await api('/api/chat/history');
        history.forEach(m => bubble(m.role, m.content));
        if (!history.length) bubble('assistant', '你好！有哪些数学问题想一起讨论？');
        loaded = true;
      } catch (error) {
        bubble('error', error.message);
      } finally {
        wait.remove();
        pending(false);
      }
    }
    if (!panel.hidden) input.focus();
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !input.value.trim()) return;
    pending(true);
    const message = input.value.trim();
    const question = bubble('user', message);
    const wait = bubble('assistant', '思考中…');
    input.value = '';
    try {
      const {reply} = await api('/api/chat', {message});
      bubble('assistant', reply);
    } catch (error) {
      question.remove();
      input.value = message;
      bubble('error', error.message);
    } finally {
      wait.remove();
      pending(false);
      if (!panel.hidden) input.focus();
    }
  });

  // 拖动后约束在视口内，展开和旋转屏幕时重新定位。
  let drag, moved = false;
  function clamp(left = widget.offsetLeft, top = widget.offsetTop) {
    const width = document.documentElement.clientWidth - widget.offsetWidth;
    const height = innerHeight - widget.offsetHeight;
    widget.style.right = `${Math.max(8, Math.min(width - left, width - 8))}px`;
    widget.style.bottom = `${Math.max(8, Math.min(height - top, height - 8))}px`;
  }
  [fab, byId('chat-header')].forEach(el => {
    el.onpointerdown = e => {
      if (e.target.closest('#chat-close')) return;
      moved = false;
      drag = {x:e.clientX, y:e.clientY, left:widget.offsetLeft, top:widget.offsetTop};
      el.setPointerCapture(e.pointerId);
    };
    el.onpointermove = e => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 5) moved = true;
      if (moved) clamp(drag.left + dx, drag.top + dy);
    };
    el.onlostpointercapture = () => { drag = null; };
  });
  fab.onclick = e => { if (!moved || !e.detail) toggle(panel.hidden); };
  byId('chat-close').onclick = () => toggle(false);
  widget.onkeydown = e => { if (e.key === 'Escape') toggle(false); };
  window.addEventListener('resize', () => clamp());
}
if (byId('chat-widget')) setupChat();

all('[data-summary]').forEach(button => {
  button.onclick = async () => {
    const text = button.previousElementSibling;
    button.disabled = true;
    text.textContent = '正在分析已批改的作答…';
    try {
      const {summary} = await api(button.dataset.summary, {});
      text.textContent = summary;
      button.textContent = '重新生成';
    } catch (error) {
      text.textContent = error.message;
      button.textContent = '重试';
    } finally {
      button.disabled = false;
    }
  };
});

// 使用本地 SVG，编号与下方文字列表对应，长知识点名称不会重叠。
all('[data-rates]').forEach(chart => {
  const rates = JSON.parse(chart.dataset.rates);
  function node(tag, attrs) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.entries(attrs).forEach(([key, value]) => el.setAttribute(key, value));
    return el;
  }
  function point(i, radius) {
    const angle = i * 2 * Math.PI / rates.length;
    return [120 + Math.sin(angle) * radius, 120 - Math.cos(angle) * radius];
  }
  const svg = node('svg', {viewBox:'0 0 240 240'});
  [90, 67.5, 45, 22.5].forEach(radius => {
    svg.append(node('polygon', {points:rates.map((_,i) => point(i,radius)).join(' '), stroke:'#d6d5f1', fill:'#f7f6ff'}));
  });
  rates.forEach((r, i) => {
    const [x2,y2] = point(i,90);
    svg.append(node('line', {x1:120,y1:120,x2,y2,stroke:'#dedcf2'}));
    const [x,y] = point(i,106);
    const label = node('text', {x,y:y+5,'text-anchor':'middle',fill:'#66618c','font-size':13});
    label.textContent = i+1;
    svg.append(label);
  });
  const values = rates.map((r,i) => point(i,(r.rate || 0)*.9));
  svg.append(node('polygon', {points:values.join(' '), stroke:'#6352df', 'stroke-width':2, fill:'#6352df40'}));
  values.forEach(([cx,cy],i) => {
    if (rates[i].rate === null) return;
    const dot = node('circle', {cx,cy,r:4,fill:'#6352df'});
    const title = node('title', {});
    title.textContent = `${rates[i].name} ${rates[i].rate}%`;
    dot.append(title);
    svg.append(dot);
  });
  chart.append(svg);
});

all('video[data-url]').forEach(video => {
  const card = video.closest('article');
  const badge = card.querySelector('[data-watched]');
  const feedback = card.querySelector('[role=status]');
  let saved = Number(video.dataset.progress);
  let progress = saved;
  let sending = false;
  let checkpoint = saved;
  async function save(final = false) {
    if (progress <= saved || (sending && !final)) return;
    sending = true;
    checkpoint = progress;
    try {
      const result = await api(video.dataset.url, {percent:progress}, true);
      saved = Math.max(saved, result.progress);
      progress = Math.max(progress, saved);
      if (result.watched) {
        badge.textContent = '已看';
        badge.className = 'badge green';
      }
      feedback.textContent = `已保存至 ${saved}%`;
      draw();
    } catch (error) {
      feedback.textContent = '进度未同步：' + error.message;
    } finally {
      sending = false;
    }
  }
  function draw() {
    card.querySelector('.bar').style.width = progress + '%';
    card.querySelector('[data-percent]').textContent = progress + '%';
  }
  video.ontimeupdate = () => {
    if (!Number.isFinite(video.duration) || !video.duration) return;
    const next = Math.min(100, Math.floor(100 * video.currentTime / video.duration));
    if (next <= progress) return;
    progress = next;
    draw();
    if (progress - checkpoint >= 5 || (progress >= 90 && checkpoint < 90)) save();
  };
  video.onpause = () => save(true);
  video.onended = () => { progress = 100; draw(); save(true); };
  video.onerror = () => { feedback.textContent = '视频加载失败，请检查网络或文件格式。'; };
  window.addEventListener('pagehide', () => save(true));
});
