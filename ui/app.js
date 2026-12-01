/* Host requests own every approval. Model text is rendered as plain text. */
const $ = selector => document.querySelector(selector);
let state, activeJob = null, pendingId = null, polling = false, busy = false;

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'The local app could not complete this request.');
  return data;
}
function error(message = '') { $('#error').textContent = message; $('#error').hidden = !message; }
function controls(working) {
  busy = working;
  for (const id of ['send', 'message', 'scope', 'chats', 'new-chat', 'add-project', 'workbook', 'sheet', 'cell-range', 'git-view']) $('#' + id).disabled = working;
  $('#activity').hidden = !working;
}
function option(value, text) { const item = document.createElement('option'); item.value = value; item.textContent = text; return item; }
function message(speaker, text, metadata) {
  const item = document.createElement('article'); item.className = 'message ' + (speaker === 'You' ? 'user' : 'assistant');
  const label = document.createElement('div'); label.className = 'speaker'; label.textContent = speaker;
  const body = document.createElement('div'); body.className = 'body'; body.textContent = text;
  item.append(label, body);
  if (metadata) { const detail = document.createElement('div'); detail.className = 'metadata'; detail.textContent = metadata; item.append(detail); }
  $('#messages').append(item);
}
function render() {
  $('#chats').replaceChildren(...state.sessions.map(s => option(s.id, s.title + ' · ' + s.created_at.slice(0, 10))));
  $('#chats').value = state.session.id;
  $('#scope').replaceChildren(option('general', 'General'), option('auto', 'Choose from my message'),
    ...state.projects.map(p => option('project:' + p.name, p.name)));
  const project = state.projects.find(p => p.id === state.session.project_id);
  $('#scope').value = state.session.selection_mode === 'project' ? 'project:' + project?.name : state.session.selection_mode;
  $('#heading').textContent = project ? 'Working with ' + project.name : 'A little help with anything.';
  $('#scope-description').textContent = project ? project.root_path : 'Ask a question or choose a project to work with its files.';
  $('#messages').replaceChildren();
  if (!state.history.length) {
    const welcome = document.createElement('div'); welcome.className = 'welcome';
    const title = document.createElement('h2'); title.textContent = 'What shall we work on?';
    const text = document.createElement('p'); text.textContent = 'Ask naturally. Choose a project when you want to work with its files. I’ll ask for permission when I need access.';
    const suggestions = document.createElement('div'); suggestions.className = 'suggestions';
    for (const prompt of ['Help me plan my week', 'Calculate (125 * 48) + 375', ...(project ? ['Show git status'] : [])]) {
      const button = document.createElement('button'); button.textContent = prompt;
      button.addEventListener('click', () => { $('#message').value = prompt; $('#message').focus(); }); suggestions.append(button);
    }
    welcome.append(title, text, suggestions); $('#messages').append(welcome);
  }
  for (const turn of state.history) {
    message('You', turn.task);
    message('Jarvis', turn.result, turn.status.replaceAll('_', ' ') + ' · ' + turn.verification.replaceAll('_', ' ') + ' · ' + turn.tool_calls + ' tool calls');
  }
}
async function refresh() { state = await api('/api/state'); render(); }
function closePermission() { if ($('#permission').open) $('#permission').close(); pendingId = null; }
function showPermission(request) {
  if (pendingId === request.id) return;
  closePermission(); pendingId = request.id;
  $('#permission-title').textContent = request.title;
  $('#permission-summary').textContent = (request.effect === 'file_write' ? 'Review the complete diff below. Approval applies only this exact change.' : 'Approve access for the current task only. You’ll be asked again for a later task.') + '\nYour request: ' + request.task;
  $('#permission-scope').textContent = request.scope;
  $('#permission-detail').textContent = request.detail;
  $('#approve').textContent = request.effect === 'file_write' ? 'Approve this change' : 'Approve for this task';
  $('#approve').disabled = $('#deny').disabled = false;
  $('#permission').showModal(); $('#deny').focus();
}
async function poll() {
  if (polling || !activeJob) return;
  polling = true;
  try {
    const job = await api('/api/tasks/' + activeJob);
    if (['completed', 'failed', 'cancelled'].includes(job.status)) {
      closePermission(); controls(false); activeJob = null;
      await refresh();
      if (job.status === 'cancelled') message('Jarvis', 'Task stopped. Pending access was denied. An operation already running may have finished.');
      else if (job.status === 'failed') error(job.result?.text || 'The task could not finish.');
      $('#message').focus();
    } else {
      controls(true);
      $('#activity-text').textContent = job.cancelled ? 'Stopping at the next safe boundary…' : job.pending ? 'Waiting for your permission…' : 'Jarvis is working…';
      if (job.pending && !job.cancelled) showPermission(job.pending); else closePermission();
    }
  } catch (err) { error(err.message + ' Reopen the page to reconnect.'); }
  finally { polling = false; if (activeJob) setTimeout(poll, 650); }
}
async function decide(approved) {
  if (!pendingId || !activeJob) return;
  $('#approve').disabled = $('#deny').disabled = true;
  try { await api('/api/tasks/' + activeJob + '/decision', {request_id: pendingId, approved}); closePermission(); }
  catch (err) { error(err.message); closePermission(); }
}
$('#approve').addEventListener('click', () => decide(true));
$('#deny').addEventListener('click', () => decide(false));
$('#permission').addEventListener('cancel', event => { event.preventDefault(); decide(false); });
$('#composer').addEventListener('submit', async event => {
  event.preventDefault(); if (busy) return;
  const task = $('#message').value.trim(); if (!task) return;
  error();
  const options = {};
  for (const [key, id] of Object.entries({workbook: 'workbook', sheet: 'sheet', cell_range: 'cell-range', git_view: 'git-view'})) {
    if ($('#' + id).value.trim()) options[key] = $('#' + id).value.trim();
  }
  controls(true);
  try {
    const job = await api('/api/tasks', {task, options, scope: {id: state.session.id, mode: state.session.selection_mode, project_id: state.session.project_id}});
    $('.welcome')?.remove(); message('You', task); $('#message').value = '';
    for (const id of ['workbook', 'sheet', 'cell-range', 'git-view']) $('#' + id).value = '';
    activeJob = job.id; poll();
  } catch (err) { controls(false); error(err.message); }
});
$('#message').addEventListener('keydown', event => { if (event.ctrlKey && event.key === 'Enter') { event.preventDefault(); $('#composer').requestSubmit(); } });
$('#stop').addEventListener('click', async () => { if (activeJob) { try { await api('/api/tasks/' + activeJob + '/cancel', {}); closePermission(); $('#activity-text').textContent = 'Stopping…'; } catch (err) { error(err.message); } } });
async function change(path, data) { error(); try { state = await api(path, data); activeJob = null; render(); } catch (err) { error(err.message); await refresh(); } }
$('#new-chat').addEventListener('click', () => change('/api/new', {}));
$('#chats').addEventListener('change', event => change('/api/resume', {session_id: event.target.value}));
$('#scope').addEventListener('change', event => { const value = event.target.value; change('/api/scope', {mode: value.startsWith('project:') ? 'project' : value, project: value.startsWith('project:') ? value.slice(8) : null}); });
$('#details-toggle').addEventListener('click', () => { $('#task-details').hidden = !$('#task-details').hidden; $('#details-toggle').setAttribute('aria-expanded', String(!$('#task-details').hidden)); });
$('#add-project').addEventListener('click', () => { $('#project-error').textContent = ''; $('#project-dialog').showModal(); });
$('#project-cancel').addEventListener('click', () => $('#project-dialog').close());
$('#project-form').addEventListener('submit', async event => {
  event.preventDefault();
  try { state = await api('/api/register', {name: $('#project-name').value.trim(), path: $('#project-path').value.trim()}); $('#project-dialog').close(); render(); }
  catch (err) { $('#project-error').textContent = err.message; }
});
(async () => { try { await refresh(); if (state.active_job) { activeJob = state.active_job; poll(); } } catch (err) { error(err.message); } })();
