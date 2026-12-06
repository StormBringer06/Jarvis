/* Host requests own every approval. Model text is rendered as plain text. */
const $ = selector => document.querySelector(selector);
let state, activeJob = null, pendingId = null, polling = false, busy = false;
let selectedProjectPath = null;
$('#effort').value = 'auto';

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
  $('#effort').disabled = working;
  busy = working;
  for (const id of ['send', 'message', 'scope', 'chats', 'new-chat', 'delete-chat', 'delete-project', 'add-project', 'add-files', 'add-folder', 'choose-project-folder', 'project-name']) $('#' + id).disabled = working;
  for (const button of $('#project-resources').querySelectorAll('button')) button.disabled = working;
  $('#activity').hidden = !working;
  $('#activity-log').hidden = !working;
  if (!working) $('#active-plan').hidden = true;
  for (const button of document.querySelectorAll('[data-file-action]')) button.disabled = working;
}
function option(value, text) { const item = document.createElement('option'); item.value = value; item.textContent = text; return item; }
function message(speaker, text, metadata, files = [], plan = null) {
  const item = document.createElement('article'); item.className = 'message ' + (speaker === 'You' ? 'user' : 'assistant');
  const label = document.createElement('div'); label.className = 'speaker'; label.textContent = speaker;
  const body = document.createElement('div'); body.className = 'body'; body.textContent = text;
  item.append(label, body);
  if (plan) {
    const details = document.createElement('details'); details.className = 'task-plan';
    const heading = document.createElement('summary'); heading.textContent = 'Task plan · ' + plan.status.replaceAll('_', ' ');
    details.append(heading);
    for (const goal of plan.goals || []) {
      const line = document.createElement('p'); line.textContent = goal.description + ' — ' + goal.status.replaceAll('_', ' '); details.append(line);
    }
    for (const node of plan.nodes || []) {
      const line = document.createElement('div'); line.textContent = node.objective + ' · ' + node.status.replaceAll('_', ' ');
      line.style.paddingInlineStart = Math.min(node.key.split('/').length - 2, 8) * 0.75 + 'rem'; details.append(line);
    }
    item.append(details);
  }
  if (metadata) { const detail = document.createElement('div'); detail.className = 'metadata'; detail.textContent = metadata; item.append(detail); }
  for (const file of files) {
    const card = document.createElement('div'); card.className = 'file-result';
    const name = document.createElement('strong'); name.textContent = file.filename;
    card.append(name);
    for (const action of (file.can_open_file ? ['file', 'folder'] : ['folder'])) {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'secondary';
      button.textContent = action === 'file' ? 'Open file' : 'Open folder'; button.dataset.fileAction = action;
      button.disabled = busy;
      button.addEventListener('click', async () => {
        button.disabled = true;
        try { await api('/api/open-result', {proposal_id: file.proposal_id, action, scope: scopeData()}); }
        catch (err) { error(err.message); }
        finally { button.disabled = busy; }
      });
      card.append(button);
    }
    item.append(card);
  }
  $('#messages').append(item);
}
function render() {
  $('#chats').replaceChildren(...state.sessions.map(s => option(s.id, s.title + ' · ' + s.created_at.slice(0, 10))));
  $('#chats').value = state.session.id;
  $('#scope').replaceChildren(option('auto', 'Infer from my request'), option('general', 'General'),
    ...state.projects.map(p => option('project:' + p.name, p.name)));
  const project = state.active_project;
  $('#scope').value = state.session.selection_mode === 'project' ? 'project:' + project?.name : state.session.selection_mode;
  $('#heading').textContent = project ? (state.session.selection_mode === 'auto' ? 'Recent project: ' : 'Working with ') + project.name : 'A little help with anything.';
  $('#scope-description').textContent = state.session.selection_mode === 'auto'
    ? 'Jarvis selects context for each message. Attachments go to the project shown here.'
    : state.session.selection_mode === 'project'
      ? 'This chat uses the selected project. Choose Infer from my request to switch context dynamically.'
      : 'General context. Select a project or Infer from my request to work with project files.';
  $('#project-resources-panel').hidden = !project;
  $('#delete-project').disabled = busy || !project;
  $('#project-root').textContent = project ? project.root_path : '';
  $('#project-resources').replaceChildren(...(project?.resources || []).map(resource => {
    const item = document.createElement('li');
    const label = document.createElement('span');
    label.textContent = (resource.kind === 'folder' ? 'Folder · ' : 'File · ') + resource.path;
    const remove = document.createElement('button');
    remove.type = 'button'; remove.textContent = '×'; remove.setAttribute('aria-label', 'Remove ' + resource.path);
    remove.addEventListener('click', () => removeResource(resource.id));
    item.append(label, remove);
    return item;
  }));
  $('#add-files').disabled = $('#add-folder').disabled = busy || !project;
  $('#messages').replaceChildren();
  if (!state.history.length) {
    const welcome = document.createElement('div'); welcome.className = 'welcome';
    const title = document.createElement('h2'); title.textContent = 'What shall we work on?';
    const text = document.createElement('p'); text.textContent = 'Ask naturally. Jarvis infers the relevant project from your request and recent work, and asks before accessing files.';
    const suggestions = document.createElement('div'); suggestions.className = 'suggestions';
    for (const prompt of ['Help me plan my week', 'Calculate (125 * 48) + 375', ...(project ? ['Show git status'] : [])]) {
      const button = document.createElement('button'); button.textContent = prompt;
      button.addEventListener('click', () => { $('#message').value = prompt; $('#message').focus(); }); suggestions.append(button);
    }
    welcome.append(title, text, suggestions); $('#messages').append(welcome);
  }
  for (const turn of state.history) {
    message('You', turn.task);
    message('Jarvis', turn.result, turn.status.replaceAll('_', ' ') + ' · ' + turn.verification.replaceAll('_', ' ') + ' · ' + turn.tool_calls + ' tool calls', turn.files || [], turn.plan);
  }
}
async function refresh() { state = await api('/api/state'); render(); }
function scopeData() {
  return {id: state.session.id, mode: state.session.selection_mode, project_id: state.session.project_id, displayed_project_id: state.active_project?.id ?? null};
}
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
      $('#activity-text').textContent = job.cancelled ? 'Stopping at the next safe boundary…' : job.pending ? 'Waiting for your permission…' : job.activity?.at(-1)?.message || 'Jarvis is working…';
      $('#activity-log').replaceChildren(...(job.activity || []).slice(-8).map(step => {
        const item = document.createElement('li'); item.textContent = step.message; return item;
      }));
      $('#active-plan').hidden = !job.plan;
      $('#active-plan-content').replaceChildren(...(job.plan?.nodes || []).map(node => {
        const item = document.createElement('div'); item.textContent = node.objective + ' · ' + node.status.replaceAll('_', ' ');
        item.style.paddingInlineStart = Math.min(node.key.split('/').length - 2, 8) * 0.75 + 'rem'; return item;
      }));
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
  controls(true);
  $('#activity-log').replaceChildren();
  try {
    const job = await api('/api/tasks', {task, options: {effort: $('#effort').value}, scope: scopeData()});
    $('.welcome')?.remove(); message('You', task); $('#message').value = '';
    activeJob = job.id; poll();
  } catch (err) { controls(false); error(err.message); }
});
$('#message').addEventListener('keydown', event => { if (event.ctrlKey && event.key === 'Enter') { event.preventDefault(); $('#composer').requestSubmit(); } });
$('#stop').addEventListener('click', async () => { if (activeJob) { try { await api('/api/tasks/' + activeJob + '/cancel', {}); closePermission(); $('#activity-text').textContent = 'Stopping…'; } catch (err) { error(err.message); } } });
async function change(path, data) { error(); try { state = await api(path, data); activeJob = null; render(); } catch (err) { error(err.message); await refresh(); } }
$('#new-chat').addEventListener('click', () => change('/api/new', {}));
$('#chats').addEventListener('change', event => change('/api/resume', {session_id: event.target.value}));
$('#scope').addEventListener('change', event => { const value = event.target.value; change('/api/scope', {mode: value.startsWith('project:') ? 'project' : value, project: value.startsWith('project:') ? value.slice(8) : null}); });
$('#delete-chat').addEventListener('click', () => $('#delete-chat-dialog').showModal());
$('#cancel-delete-chat').addEventListener('click', () => $('#delete-chat-dialog').close());
$('#confirm-delete-chat').addEventListener('click', async () => {
  $('#delete-chat-dialog').close();
  await change('/api/delete-chat', {scope: scopeData()});
});
$('#delete-project').addEventListener('click', () => {
  const project = state.active_project;
  if (!project) return;
  $('#delete-project-description').textContent = `Remove ${project.name} from Jarvis? Its files and folders will remain untouched. Existing chats are kept and returned to inferred context.`;
  $('#delete-project-dialog').dataset.projectId = project.id;
  $('#delete-project-dialog').showModal();
});
$('#cancel-delete-project').addEventListener('click', () => $('#delete-project-dialog').close());
$('#confirm-delete-project').addEventListener('click', async () => {
  const projectId = Number($('#delete-project-dialog').dataset.projectId);
  $('#delete-project-dialog').close();
  await change('/api/delete-project', {project_id: projectId, scope: scopeData()});
});
$('#add-project').addEventListener('click', () => { $('#project-error').textContent = ''; $('#project-dialog').showModal(); });
$('#project-cancel').addEventListener('click', () => $('#project-dialog').close());
$('#project-form').addEventListener('submit', async event => {
  event.preventDefault();
  try { state = await api('/api/register', {name: $('#project-name').value.trim(), path: selectedProjectPath, scope: scopeData()}); $('#project-dialog').close(); selectedProjectPath = null; render(); }
  catch (err) { $('#project-error').textContent = err.message; }
});
function showProjectFolder() {
  const name = $('#project-name').value.trim();
  $('#chosen-project-folder').textContent = selectedProjectPath || (name ? `Will create Jarvis\\projects\\${name}` : 'A new folder will be created inside Jarvis\\projects.');
  $('#reset-project-folder').hidden = !selectedProjectPath;
}
$('#project-name').addEventListener('input', showProjectFolder);
$('#reset-project-folder').addEventListener('click', () => { selectedProjectPath = null; showProjectFolder(); });
$('#project-dialog').addEventListener('close', () => { selectedProjectPath = null; showProjectFolder(); });
$('#choose-project-folder').addEventListener('click', async () => {
  $('#project-error').textContent = '';
  try {
    const result = await api('/api/pick-project-folder', {scope: scopeData()});
    if (result.path) { selectedProjectPath = result.path; showProjectFolder(); }
  } catch (err) { $('#project-error').textContent = err.message; }
});
async function addResources(kind) {
  if (busy) return;
  error(); controls(true);
  try { state = await api('/api/add-resources', {kind, scope: scopeData()}); render(); }
  catch (err) { error(err.message); await refresh(); }
  finally { controls(false); }
}
async function removeResource(resourceId) {
  if (busy) return;
  error(); controls(true);
  try { state = await api('/api/remove-resource', {resource_id: resourceId, scope: scopeData()}); render(); }
  catch (err) { error(err.message); await refresh(); }
  finally { controls(false); }
}
$('#add-files').addEventListener('click', () => addResources('files'));
$('#add-folder').addEventListener('click', () => addResources('folder'));
$('#effort').addEventListener('change', () => {
  $('#effort-description').textContent = {
    auto: 'Auto lets Jarvis choose when to use a task plan.',
    instant: 'Instant uses direct answers and tools without delegation. It can still ask permission.',
    delegate: 'Delegate starts a specialist task plan. Complex work may take longer.'
  }[$('#effort').value];
});
(async () => { try { await refresh(); if (state.active_job) { activeJob = state.active_job; poll(); } } catch (err) { error(err.message); } })();
