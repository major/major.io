(() => {
  const key = 'marginalia-theme';
  const root = document.documentElement;
  const media = matchMedia('(prefers-color-scheme: dark)');
  const controls = document.getElementById('theme-controls');
  const toggle = document.getElementById('theme-toggle');
  const reset = document.getElementById('theme-reset');
  const current = () => root.dataset.theme || (media.matches ? 'dark' : 'light');
  function update() {
    const next = current() === 'dark' ? 'light' : 'dark';
    toggle.textContent = next === 'light' ? '☀ Light' : '☾ Dark';
    toggle.setAttribute('aria-label', `Switch to ${next} mode`);
    reset.hidden = !root.dataset.theme;
    reset.setAttribute('aria-label', 'Follow system appearance');
  }
  function apply(value) {
    if (value === 'light' || value === 'dark') root.dataset.theme = value;
    else delete root.dataset.theme;
    update();
  }
  function save(value) {
    apply(value);
    try {
      if (value) localStorage.setItem(key, value);
      else localStorage.removeItem(key);
    } catch {}
  }
  toggle.addEventListener('click', () => save(current() === 'dark' ? 'light' : 'dark'));
  reset.addEventListener('click', () => save(null));
  media.addEventListener('change', update);
  window.addEventListener('storage', e => {
    if (e.key === key || e.key === null) apply(e.newValue);
  });
  update();
  controls.hidden = false;
})();
