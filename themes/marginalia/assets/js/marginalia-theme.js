(() => {
  const key = 'marginalia-theme';
  const root = document.documentElement;
  const select = document.getElementById('theme-select');

  /** Apply a manual theme or let CSS follow the system preference. */
  function apply(value) {
    if (value === 'light' || value === 'dark') root.dataset.theme = value;
    else delete root.dataset.theme;
    select.value = root.dataset.theme || 'system';
  }

  select.addEventListener('change', () => {
    const value = select.value;
    apply(value);
    try {
      if (value === 'system') localStorage.removeItem(key);
      else localStorage.setItem(key, value);
    } catch {}
  });
  window.addEventListener('storage', e => {
    if (e.key === key || e.key === null) apply(e.newValue);
  });
  apply(root.dataset.theme);
  select.hidden = false;
})();
