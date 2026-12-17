const select = selector => document.querySelector(selector);
document.documentElement.classList.add('interactive');

function toggle(button, target) {
  if (!button) return;
  button.addEventListener('click', () => {
    const open = button.getAttribute('aria-expanded') !== 'true';
    button.setAttribute('aria-expanded', String(open));
    target.classList.toggle('open', open);
  });
}
toggle(select('.nav-toggle'), select('#sections'));
toggle(select('.more'), select('#extra'));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    const button = select('.nav-toggle[aria-expanded=true]') || select('.more[aria-expanded=true]');
    button?.click();
    button?.focus();
  }
});

const filters = select('.filters');
filters?.addEventListener('search', event => {
  if (event.target.value === '') filters.requestSubmit();
});
const rows = [...document.querySelectorAll('.task-row')];
const collapsed = new Set();
select('.task-list')?.addEventListener('click', event => {
  const button = event.target.closest('.toggle');
  if (!button) return;
  const id = button.closest('li').dataset.id;
  if (collapsed.has(id)) collapsed.delete(id);
  else collapsed.add(id);
  button.setAttribute('aria-expanded', String(!collapsed.has(id)));
  function updateTree() {
    const hidden = new Set();
    for (const row of rows) {
      const parent = row.dataset.parent;
      const hide = collapsed.has(parent) || hidden.has(parent);
      if (hide) hidden.add(row.dataset.id);
      row.hidden = hide;
    }
  }
  if (document.startViewTransition) {
    matchRows();
    document.startViewTransition(() => {
      updateTree();
      matchRows();
    });
  } else updateTree();
});

// Match visible tasks across list, board and filter changes.
function matchRows() {
  for (const row of rows) {
    const rect = row.getBoundingClientRect();
    row.style.viewTransitionName = rect.bottom > 0 && rect.top < innerHeight ? 'task-' + row.dataset.id : 'none';
  }
}
window.addEventListener('pageswap', event => {
  event.viewTransition?.ready.catch(() => {});
  matchRows();
});
window.addEventListener('pagereveal', matchRows);
const drop = select('.drop');
if (drop) {
  drop.addEventListener('dragover', event => {
    event.preventDefault();
    drop.classList.add('over');
  });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', event => {
    event.preventDefault();
    drop.classList.remove('over');
    if (event.dataTransfer.files.length === 1) drop.querySelector('input').files = event.dataTransfer.files;
  });
}
document.addEventListener('submit', event => {
  if (event.submitter?.name === "offline") return;
  if (event.target.getAttribute('aria-busy')) event.preventDefault();
  else event.target.setAttribute('aria-busy', 'true');
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[aria-busy]').forEach(form => form.removeAttribute('aria-busy'));
});

const board = select('.board');
if (board) {
  let card;
  for (const row of rows) {
    if (!row.querySelector('.move')) continue;
    row.draggable = true;
    row.addEventListener('dragstart', event => {
      if (event.target !== row) return;
      card = row;
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', '#' + row.dataset.id);
      card.classList.add('dragging');
    });
  }
  function destination(event) {
    const column = event.target.closest('[data-state]');
    return column && card?.querySelector('button[value="' + column.dataset.state + '"]');
  }
  board.addEventListener('dragover', event => {
    if (!destination(event)) return;
    event.preventDefault();
    event.target.closest('[data-state]').classList.add('over');
  });
  board.addEventListener('dragleave', event => {
    const column = event.target.closest('[data-state]');
    if (!column?.contains(event.relatedTarget)) column?.classList.remove('over');
  });
  board.addEventListener('drop', event => {
    event.preventDefault();
    const button = destination(event);
    if (button) button.form.requestSubmit(button);
  });
  board.addEventListener('dragend', () => {
    card?.classList.remove('dragging');
    board.querySelectorAll('.over').forEach(column => column.classList.remove('over'));
    card = null;
  });
}

// Native selects keep their keyboard behavior. Show the full choice when it does not fit.
const captions = new Map();
const filterCaption = document.createElement('div');
filterCaption.className = 'filter-caption';
filters?.append(filterCaption);
const measure = document.createElement('canvas').getContext('2d');
const titleFields = document.querySelectorAll('textarea[name=title], .proposed textarea');
function fitFields() {
  const hints = [];
  for (const [field, caption] of captions) {
    const value = field.selectedOptions[0]?.textContent || '';
    const style = getComputedStyle(field);
    measure.font = style.fontWeight + ' ' + style.fontSize + ' ' + style.fontFamily;
    const clipped = field.clientWidth > 0 && measure.measureText(value).width + 42 > field.clientWidth;
    if (caption) {
      caption.hidden = !clipped;
      caption.textContent = clipped ? value : '';
    } else if (clipped) {
      hints.push(value);
    }
  }
  filterCaption.textContent = hints.join(' · ');
  for (const titleField of titleFields) {
    if (CSS.supports('field-sizing', 'content') || !titleField.clientWidth) continue;
    titleField.style.height = 'auto';
    titleField.style.height = titleField.scrollHeight + 2 + 'px';
  }
}
for (const field of document.querySelectorAll('select')) {
  const caption = field.closest('label') ? document.createElement('small') : null;
  if (caption) {
    caption.className = 'selection-caption';
    caption.setAttribute('aria-hidden', 'true');
    field.after(caption);
  }
  captions.set(field, caption);
  field.addEventListener('change', fitFields);
}
for (const titleField of titleFields) titleField.addEventListener('input', fitFields);
if (captions.size || titleFields.length) {
  const observer = new ResizeObserver(() => requestAnimationFrame(fitFields));
  for (const field of captions.keys()) observer.observe(field);
  for (const titleField of titleFields) observer.observe(titleField);
  document.fonts.ready.then(fitFields);
}

const density = select('#density');
if (density) {
  const update = () => document.documentElement.classList.toggle('expanded', density.checked);
  try { density.checked = localStorage.getItem('flowci.columns') === 'full'; } catch {}
  update();
  density.addEventListener('change', () => {
    try { localStorage.setItem('flowci.columns', density.checked ? 'full' : 'basic'); } catch {}
    if (document.startViewTransition) {
      matchRows();
      document.startViewTransition(() => { update(); matchRows(); });
    } else update();
  });
}

function enter() {
  const items = document.querySelectorAll('.task-row, .directory > li, .knowledge-list li');
  [...items].slice(0, 8).forEach((item, i) => { item.style.animationDelay = i * 48 + 'ms'; });
  document.body.classList.add('intro');
  setTimeout(() => document.body.classList.remove('intro'), 900);
}
if ('onpagereveal' in window) {
  window.addEventListener('pagereveal', event => {
    if (!event.viewTransition) enter();
    else event.viewTransition.ready.catch(enter);
  });
} else enter();

const platform = select('#platform');
if (platform) {
  platform.value = /Mac/i.test(navigator.platform) ? 'mac' : /Linux/i.test(navigator.platform) ? 'linux' : 'windows';
  const launchers = {windows:'Запустите скачанный файл EXE.', mac:'Откройте файл DMG. В Finder выберите диск FlowCI и дважды нажмите приложение FlowCI.', linux:'Распакуйте ZIP и откройте FlowCI.sh.'};
  const showFile = () => { select('#launcher').textContent = launchers[platform.value]; };
  platform.addEventListener('change', showFile);
  showFile();
}

const showPasswords = select('#show-passwords');
if (showPasswords) {
  const inputs = showPasswords.form.querySelectorAll('input[type=password]');
  showPasswords.closest('label').hidden = false;
  showPasswords.addEventListener('change', () => {
    for (const input of inputs) input.type = showPasswords.checked ? 'text' : 'password';
  });
  const hidePasswords = () => {
    showPasswords.checked = false;
    for (const input of inputs) input.type = 'password';
  };
  showPasswords.form.addEventListener('submit', hidePasswords);
  window.addEventListener('pagehide', hidePasswords);
}

for (const row of document.querySelectorAll('.review-entry')) {
  const project = row.querySelector('select[name^="project-"]');
  const task = row.querySelector('select[name^="task-"]');
  project.addEventListener('change', () => {
    task.value = 'auto';
    for (const opt of task.options) if (/^\d+$/.test(opt.value)) opt.disabled = true;
    select('.review button:not([name])').disabled = true;
    select('.review button[name=review]').focus();
    fitFields();
  });
}
