// 通用表单、导航及题库交互。所有 POST 仍可由浏览器原生提交。
const byId = id => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];

function formError(form, message) {
  let alert = form.querySelector('[role="alert"]');
  if (!alert) {
    alert = document.createElement('div');
    alert.className = 'alert';
    alert.role = 'alert';
    form.prepend(alert);
  }
  alert.textContent = message;
  alert.scrollIntoView({block: 'nearest'});
}

function validate(form) {
  const empty = all('input[required],textarea[required]', form)
    .find(field => !field.disabled && !field.value.trim());
  if (empty) {
    empty.focus();
    return '必填项不能只包含空格。';
  }
  const files = all('input[type=file]', form).flatMap(input => [...input.files]);
  if (files.some(file => !file.size)) return '请选择内容不为空的文件。';
  if (files.reduce((total, f) => total + f.size, 0) >= 8 * 1024 * 1024) {
    return '本次提交超过 8 MB，请减少文件数量或压缩后重试。';
  }
  const due = form.elements.namedItem('due_at');
  if (due?.value && new Date(due.value) <= new Date()) return '截止时间应晚于当前时间。';
  if (form.id === 'publish' && !form.querySelector('[name=question_ids]:checked')) {
    return '请至少选择一道题目。';
  }
  if (form.id === 'submission' && !files.length && !form.querySelector('.photo-thumb') &&
      !all('[name^=answer_]', form).some(el => el.type === 'radio' ? el.checked : el.value.trim())) {
    return '请至少完成一道题或上传作答照片。';
  }
  if (form.matches('[data-editor]') && form.elements.namedItem('type').value === 'choice') {
    const options = form.elements.options_text.value.split('\n').filter(line => line.trim());
    const letter = form.elements.correct_option.value.toUpperCase();
    if (options.length < 2 || options.length > 26 || letter.charCodeAt(0) - 65 >= options.length) {
      return '请填写 2 至 26 个选项及对应的正确答案字母。';
    }
  }
}

document.addEventListener('submit', event => {
  const form = event.target;
  if (event.defaultPrevented || form.id === 'chat-form') return;
  if (form.dataset.busy || (form.dataset.confirm && !confirm(form.dataset.confirm))) {
    event.preventDefault();
    return;
  }
  const error = validate(form);
  if (error) {
    event.preventDefault();
    formError(form, error);
    return;
  }
  if (form.id === 'login') {
    try {
      if (byId('remember').checked) localStorage.setItem('math.username', byId('username').value.trim());
      else localStorage.removeItem('math.username');
    } catch { /* 隐私模式下仍允许登录。 */ }
  }
  const button = event.submitter;
  if (!button) return;
  form.dataset.busy = 'true';
  button.setAttribute('aria-busy', 'true');
  button.originalNodes = [...button.childNodes];
  button.textContent = button.dataset.loading || '处理中…';
});

// 浏览器返回缓存页面时恢复按钮状态。
window.addEventListener('pageshow', () => {
  all('form[data-busy]').forEach(form => {
    delete form.dataset.busy;
    const button = form.querySelector('[aria-busy]');
    if (button?.originalNodes) button.replaceChildren(...button.originalNodes);
    button?.removeAttribute('aria-busy');
  });
  const active = document.querySelector('nav [aria-current]');
  if (active) active.parentNode.scrollLeft = active.offsetLeft - active.parentNode.offsetLeft;
});

if (byId('login')) {
  try {
    const username = localStorage.getItem('math.username');
    if (username && !byId('username').value) byId('username').value = username;
    byId('remember').checked = Boolean(username);
  } catch { /* 存储不可用时无需自动填写。 */ }
}
document.querySelector('.eye')?.addEventListener('click', event => {
  const show = byId('password').type === 'password';
  byId('password').type = show ? 'text' : 'password';
  event.currentTarget.setAttribute('aria-pressed', show);
  event.currentTarget.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
});
if (byId('register')) {
  const syncRole = () => {
    const teacher = byId('register').elements.role.value === 'teacher';
    byId('invite').hidden = teacher;
    const code = byId('register').elements.invite_code;
    code.disabled = teacher;
    code.required = !teacher;
  };
  byId('register').addEventListener('change', syncRole);
  syncRole();
}

all('[data-editor]').forEach(form => {
  const type = form.elements.namedItem('type');
  const choice = form.querySelector('[data-choice]');
  const update = () => {
    choice.hidden = type.value !== 'choice';
    all('input,textarea', choice).forEach(input => {
      input.required = !choice.hidden;
      input.disabled = choice.hidden;
    });
  };
  type.addEventListener('change', update);
  update();
});

all('[data-bank]').forEach(bank => {
  const filter = bank.querySelector('[data-filter]');
  const groups = all('details', bank);
  const count = bank.querySelector('[data-count]');
  const update = () => {
    if (count) count.textContent = `已选 ${all(':checked', bank).length} 题`;
  };
  bank.addEventListener('change', update);
  update();
  const search = () => {
    const term = filter.value.trim().toLowerCase();
    groups.forEach(group => {
      const rows = all('.question', group);
      rows.forEach(row => {
        const text = row.querySelector('.preview').textContent + row.querySelector('template').content.querySelector('.stem').textContent;
        row.hidden = !text.toLowerCase().includes(term);
      });
      group.hidden = !rows.some(row => !row.hidden);
      group.open = !group.hidden && Boolean(term);
    });
    bank.querySelector('[data-no-matches]').hidden = groups.some(group => !group.hidden);
  };
  filter.addEventListener('input', search);
  filter.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
  search();
});

function preview(title, content) {
  const dialog = document.createElement('dialog');
  const heading = document.createElement('div');
  const close = document.createElement('button');
  heading.className = 'between';
  heading.textContent = title;
  close.textContent = '关闭';
  close.className = 'secondary';
  close.onclick = () => dialog.close();
  heading.append(close);
  dialog.append(heading, content);
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
}
all('.preview').forEach(button => {
  button.onclick = () => preview('题目详情', button.nextElementSibling.content.cloneNode(true));
});
all('.photo-thumb').forEach(photo => {
  photo.tabIndex = 0;
  photo.setAttribute('role', 'button');
  photo.onclick = () => {
    const image = new Image();
    image.src = photo.src;
    image.alt = photo.alt;
    preview(photo.alt, image);
  };
  photo.onkeydown = event => { if (event.key === 'Enter') photo.click(); };
});
all('table').forEach(table => {
  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  table.before(wrap);
  wrap.append(table);
});
all('.row-link').forEach(row => {
  row.onclick = event => { if (!event.target.closest('a')) row.querySelector('a').click(); };
});
all('[data-copy]').forEach(button => {
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.textContent = '已复制';
    } catch {
      button.textContent = '请手动复制';
    }
  };
});
document.querySelector('[data-back]')?.addEventListener('click', () => history.back());

// 解析完成时提示刷新，不打断当前的选题和批改。
if (document.querySelector('[data-processing]')) {
  const watched = all('[data-processing]');
  let tries = 0;
  const check = async () => {
    try {
      const response = await fetch(location.href, {cache:'no-store'});
      if (!response.ok || response.redirected) throw new Error();
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (all('[data-processing]', doc).length < watched.length || ++tries >= 40) {
        const refresh = document.createElement('button');
        refresh.type = 'button';
        refresh.textContent = tries >= 40 ? '刷新查看解析进度' : '有新的解析结果，点击刷新';
        refresh.onclick = () => location.reload();
        document.querySelector('main').prepend(refresh);
        return;
      }
      setTimeout(check, 5000);
    } catch {
      watched[0].textContent = '进度获取失败，请刷新页面。';
      watched[0].classList.remove('loading');
    }
  };
  setTimeout(check, 5000);
}
