/* Project-specific MCP settings. Connection and authentication belong to each provider. */
(function () {
  const section = document.createElement('section');
  section.id = 'mcp';
  section.className = 'section';
  section.innerHTML = `
    <div class="grid">
      <section class="card full">
        <h2>Servidores MCP</h2>
        <div class="form-row">
          <label>Proveedor<select id="mcpProvider"><option value="codex">Codex</option>
            <option value="opencode">OpenCode</option></select></label>
          <button type="button" class="secondary" id="mcpReload">Actualizar servidores</button>
        </div>
        <p id="mcpFilePath" class="muted"></p>
        <p id="mcpStatus" role="status"></p>
        <div id="mcpServers" class="list"></div>
      </section>
      <section class="card full">
        <h2>Importar configuración</h2>
        <p>Abre o pega un JSON o TOML. Los servidores nuevos se guardan desactivados.</p>
        <form id="mcpImport">
          <label>Archivo de configuración<input type="file" id="mcpFile" accept=".json,.toml"></label>
          <label>Configuración MCP<textarea id="mcpSource" rows="8" spellcheck="false"
            placeholder='{"mcpServers":{"documentacion":{"url":"https://developers.openai.com/mcp"}}}' required></textarea></label>
          <div class="actions"><button type="submit" class="primary" id="mcpImportButton">Importar servidores</button></div>
        </form>
      </section>
    </div>`;
  document.querySelector('main.main').appendChild(section);
  const tab = document.createElement('button');
  tab.dataset.page = 'mcp';
  tab.textContent = 'MCP';
  document.querySelector('.nav').appendChild(tab);
  const $ = (id) => document.getElementById(id);
  const provider = $('mcpProvider');
  const status = $('mcpStatus');
  const servers = $('mcpServers');
  const source = $('mcpSource');
  const file = $('mcpFile');
  const importButton = $('mcpImportButton');
  let loadedProject = null;
  let revision = null,
    writable = false,
    requestId = 0;

  async function send(action, extra = {}) {
    const project = state.selected_project?.path;
    const target = provider.value;
    if (action !== 'list' && project !== loadedProject) {
      status.textContent = 'El proyecto cambió. Actualiza los servidores antes de guardar.';
      return;
    }
    const id = ++requestId;
    importButton.disabled = true;
    servers.replaceChildren();
    $('mcpFilePath').textContent = '';
    if (!project) {
      status.textContent = 'Selecciona un proyecto para consultar sus servidores.';
      return;
    }
    status.textContent = action === 'list' ? 'Leyendo configuración…' : 'Guardando configuración…';
    const current = () => id === requestId && project === state.selected_project?.path;
    try {
      const result = await api('/api/project/mcp', 'POST', {
        project_path: project,
        provider: target,
        action,
        revision,
        ...extra,
      });
      if (!current()) return;
      loadedProject = project;
      revision = result.revision;
      writable = result.writable;
      $('mcpFilePath').textContent = result.path;
      if (action === 'import') {
        source.value = '';
        file.value = '';
      }
      status.textContent = writable
        ? action === 'list'
          ? ''
          : 'Cambios guardados. Vuelve a abrir la sesión del proveedor.'
        : 'El archivo forma parte del repositorio y se muestra en modo lectura.';
      if (!result.servers.length) servers.textContent = 'Todavía no hay servidores configurados.';
      for (const { name, enabled, transport, manageable } of result.servers) {
        const row = document.createElement('div');
        row.className = 'item';
        const title = document.createElement('strong');
        title.textContent = name;
        const description = document.createElement('p');
        description.textContent = `${transport} · ${enabled ? 'Activado' : 'Desactivado'}`;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'secondary';
        button.textContent = enabled ? 'Desactivar' : 'Activar';
        button.setAttribute('aria-label', button.textContent + ' ' + name);
        button.disabled = !manageable;
        button.onclick = () => {
          if (!enabled && !window.confirm(`¿Activar «${name}» en este proyecto?`)) return;
          send('toggle', { name, enabled: !enabled });
        };
        row.append(title, description, button);
        servers.append(row);
      }
    } catch (error) {
      if (!current()) return;
      revision = null;
      writable = false;
      status.textContent = error.message;
    } finally {
      if (current()) importButton.disabled = !writable;
    }
  }

  tab.onclick = () => {
    document
      .querySelectorAll('.nav button,.section')
      .forEach((item) => item.classList.remove('active'));
    tab.classList.add('active');
    section.classList.add('active');
    $('title').textContent = 'MCP';
    send('list');
  };
  provider.onchange = $('mcpReload').onclick = () => send('list');
  file.onchange = async () => {
    const selected = file.files[0];
    if (!selected) return;
    if (selected.size > 256 * 1024) {
      status.textContent = 'El archivo supera 256 KiB.';
      return;
    }
    try {
      const text = await selected.text();
      if (file.files[0] === selected) source.value = text;
    } catch (error) {
      status.textContent = error.message;
    }
  };
  $('mcpImport').onsubmit = (event) => {
    event.preventDefault();
    if (!importButton.disabled) send('import', { source: source.value });
  };
  importButton.disabled = true;
})();
