(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const html = document.documentElement;
  const form = $('form');
  const user = $('#username'), password = $('#password'), submit = $('#submit');
  const alert = $('#error'), label = $('#submit span');
  const eye = $('#eye'), theme = $('#theme');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const {login, demoUser, demoPass} = document.body.dataset;
  // Only the preconfigured desktop demo explicitly supplies public sample values.
  if (login === 'local' && demoUser && demoPass) {
    user.value = demoUser;
    password.value = demoPass;
  }

  function updateTheme() {
    const text = html.dataset.theme === 'light' ? '切换深色主题' : '切换浅色主题';
    theme.title = text;
    theme.setAttribute('aria-label', text);
  }
  updateTheme();
  theme.onclick = () => {
    html.dataset.theme = html.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('qi-theme', html.dataset.theme); } catch {}
    updateTheme();
    window.dispatchEvent(new Event('qi-theme-change'));
  };
  eye.onclick = () => {
    const show = password.type === 'password';
    password.type = show ? 'text' : 'password';
    eye.setAttribute('aria-pressed', String(show));
    eye.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
  };
  const panel = $('.panel');
  panel.addEventListener('pointermove', event => {
    if (reduced.matches || event.pointerType === 'touch') return;
    const rect = panel.getBoundingClientRect();
    panel.style.setProperty('--x', (event.clientX - rect.left) + 'px');
    panel.style.setProperty('--y', (event.clientY - rect.top) + 'px');
  });
  form.oninput = () => { alert.textContent = ''; };
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    label.textContent = '登录中…';
    document.body.classList.add('busy');
    alert.textContent = '';
    let response;
    try {
      response = await fetch('/api/login', {
        method:'POST', headers:{'Content-Type':'application/json', 'X-QuoteIntel':'roadshow'},
        body:JSON.stringify({username:user.value, password:password.value})
      });
      if (!response.ok || !(await response.json()).ok) throw Error();
    } catch {
      alert.textContent = response?.status === 401 ? '用户名或密码不正确，请重试。' : '登录暂时不可用，请稍后重试。';
      submit.disabled = false;
      document.body.classList.remove('busy');
      label.textContent = '登录';
      password.focus();
      password.select();
      if (!reduced.matches) form.animate?.([{transform:'translateX(-4px)'},{transform:'translateX(4px)'},{transform:'none'}],{duration:240});
      return;
    }
    const box = $('.drawing').getBoundingClientRect();
    const origin = {x:box.left + box.width/2, y:box.top + box.height/2};
    document.body.classList.remove('busy');
    document.body.classList.add('entering');
    $('.shell').inert = true;
    label.textContent = '登录成功';
    window.dispatchEvent(new Event('qi-enter'));
    // Replacing the same fragment alone would keep the login document alive.
    const onDone = () => location.pathname === '/' ? location.reload() : location.replace('/' + location.hash);
    try { window.quoteEntry({origin, onDone}); } catch { onDone(); }
  };
  window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
})();
