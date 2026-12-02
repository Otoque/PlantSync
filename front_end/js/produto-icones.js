const paths={
 inicio:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 lotes:'M3 7l9-5 9 5-9 5z M3 7v10l9 5 9-5V7 M12 12v10 M7 4l9 5',
 viagens:'M2 5h12v12H2z M14 9h4l4 5v3h-8 M7 17a2 2 0 1 0 0 .1 M18 17a2 2 0 1 0 0 .1',
 ambientes:'M9 4v10a4 4 0 1 0 6 0V4a3 3 0 0 0-6 0 M12 8v9 M19 5h2 M19 9h2',
 alertas:'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9 M10 21h4',
 etiquetas:'M3 3h6v6H3z M15 3h6v6h-6z M3 15h6v6H3z M15 15h3v3h3v3h-6z M21 12v2 M12 3v6 M12 12h3 M3 12h6 M12 18v3',
 configuracoes:'M9 3h6l1 4 4 1v8l-4 1-1 4H9l-1-4-4-1V8l4-1z M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',
 empresas:'M4 22V3h12v19 M16 10h5v12 M8 7h4 M8 11h4 M8 15h4 M9 22v-3h3v3',
 preparacao:'M3 7l9-5 9 5-9 5z M3 7v10l9 5 9-5V7 M12 12v10',
 conferencia:'M9 5H5v16h14V5h-4 M9 3h6v4H9z M8 12l2 2 5-5 M8 18h8',
 transito:'M2 5h12v12H2z M14 9h4l4 5v3h-8 M7 17a2 2 0 1 0 0 .1 M18 17a2 2 0 1 0 0 .1',
 recebido:'M5 12l4 4 10-10',
 menu:'M4 6h16 M4 12h16 M4 18h16',fechar:'M5 5l14 14 M19 5L5 19',
 mais:'M12 5v14 M5 12h14',seta:'M5 12h14 M14 7l5 5-5 5',
 recentrar:'M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6 M8 12h8 M12 8v8'
};

export function icon(name){
 if(!Object.hasOwn(paths,name))return '';
 return `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="${paths[name]}"/></svg>`;
}
