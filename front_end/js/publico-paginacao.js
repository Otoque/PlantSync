export function publicPager(page, target) {
  if (target !== 'readings' && target !== 'route') return '';
  const {offset, limit, total, count} = page;
  const first = count ? offset + 1 : 0;
  const last = count ? offset + count : 0;
  return `<p role="status">Exibindo ${first} a ${last} de ${total} registros.</p>
    <div class="actions">
      <button type="button" class="btn" data-public-page="${target}" data-offset="${Math.max(0, offset-limit)}" ${offset<=0 ? 'disabled' : ''}>Anterior</button>
      <button type="button" class="btn" data-public-page="${target}" data-offset="${offset+limit}" ${offset+limit>=total ? 'disabled' : ''}>Próxima</button>
    </div>`;
}
