// Measures the storefront search for the 50 control queries: number of results and the
// first 5 products of /search and of the predictive search, with stock and tags.
// Run with the Playwright tool `browser_run_code_unsafe` (argument `filename`); it opens
// its own page and closes it. The result is saved as JSON; make the table with
//   python scripts/search_measure_table.py <json> <csv>
async (page) => {
  const OUT = '/Users/kiril/IdeaProjects/.playwright-mcp/search-after-2026-12-24.json';
  const QUERIES = [
    ['моваген флакон','real-product'],['vichy','real-brand'],['лепенки за отслабване','real-need'],['невен','real-need'],
    ['bella','real-brand'],['cerave','real-brand'],['колаген','real-need'],['avene','real-brand'],['омега 3','real-need'],
    ['парацетамол','real-medicine-name'],['ибупрофен','real-medicine-name'],['нурофен','real-medicine-name'],
    ['тест за бременност','real-need'],['магнезий','real-need'],['памперси','real-need'],['спрей за нос','real-need'],
    ['витамин д','real-need'],['clear blue','real-brand'],['krem bella','real-brand'],['памперси гащи','real-need'],
    ['хрема','symptom'],['кашлица','symptom'],['температура','symptom'],['болки в гърлото','symptom'],['алергия','symptom'],
    ['киселини','symptom'],['запек','symptom'],['безсъние','symptom'],['стрес','symptom'],['имунитет','need'],
    ['пробиотик','need'],['термометър','need'],
    ['vitamin c','latin'],['magnezii','latin'],['тест за бременост','real-typo'],
    ['paracetamol','medicine-latin'],['nurofen','medicine-latin'],['aspirin','medicine-latin'],['analgin','medicine-latin'],['ибопрофен','medicine-typo'],
    ['виши','real-brand-cyrillic'],['мустела','real-brand-cyrillic'],['биотрейд','real-brand-cyrillic'],['авен','brand-cyrillic'],['сераве','brand-cyrillic'],
    ['дюрекс','brand-cyrillic'],['урьож','brand-cyrillic'],['авент','brand-cyrillic'],['юсерин','brand-cyrillic'],['гарние','brand-cyrillic']
  ];
  const p = await page.context().newPage();
  try {
    await p.setViewportSize({width: 1440, height: 900});
    await p.goto('https://viapharma.us/pages/faq', {waitUntil: 'domcontentloaded'});
    const data = await p.evaluate(async (QUERIES) => {
      const sleep = ms => new Promise(r => setTimeout(r, ms));
      const get = async (url, json) => {
        for (let i = 0; i < 4; i++) {
          const r = await fetch(url, {credentials: 'same-origin', cache: 'no-store'});
          if (r.status === 429 || r.status >= 500) { await sleep(3000 * (i + 1)); continue; }
          if (!r.ok) return {err: r.status};
          return json ? await r.json() : await r.text();
        }
        return {err: 'retry'};
      };
      const prod = {};
      const rows = [];
      for (const [q, kind] of QUERIES) {
        const row = {q, kind, at: new Date().toISOString()};
        const s = await get('/search/suggest.json?q=' + encodeURIComponent(q) + '&resources[type]=product&resources[limit]=10', true);
        if (s.err) { row.pred_err = s.err; row.pred = []; }
        else {
          const ps = s.resources.results.products || [];
          row.pred_n = ps.length;
          row.pred = ps.slice(0, 5).map(x => x.handle);
          for (const x of ps) prod[x.handle] = {title: x.title, available: x.available, tags: x.tags || [], type: x.type, vendor: x.vendor};
        }
        // the same address the header search form opens
        const html = await get('/search?q=' + encodeURIComponent(q) + '&type=product&options%5Bprefix%5D=last', false);
        if (html.err) { row.search_err = html.err; row.search = []; }
        else {
          const d = new DOMParser().parseFromString(html, 'text/html');
          const m = d.title.match(/Търсене:\s*([\d\s.,]+)\s*резултат/);
          const grid = d.querySelector('#product-grid');
          const hs = [];
          if (grid) for (const a of grid.querySelectorAll('a[href*="/products/"]')) {
            const h = decodeURIComponent(a.getAttribute('href').split('/products/')[1].split(/[?#]/)[0]);
            if (!hs.includes(h)) hs.push(h);
          }
          row.search_n = m ? parseInt(m[1].replace(/[^\d]/g, ''), 10) : (hs.length ? -1 : 0);
          row.search = hs.slice(0, 5);
        }
        for (const h of [...row.pred, ...row.search]) {
          if (prod[h]) continue;
          const j = await get('/products/' + encodeURIComponent(h) + '.js', true);
          prod[h] = j.err ? {title: '?', available: null, tags: [], err: j.err} : {title: j.title, available: j.available, tags: j.tags || [], type: j.type, vendor: j.vendor};
          await sleep(150);
        }
        rows.push(row);
        await sleep(250);
      }
      return {rows, prod};
    }, QUERIES);
    // the tool has no file access of its own: the page offers the JSON as a download
    const [dl] = await Promise.all([
      p.waitForEvent('download'),
      p.evaluate((data) => {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([JSON.stringify(data)], {type: 'application/json'}));
        a.download = 'search-measure.json';
        document.body.appendChild(a); a.click();
      }, data)
    ]);
    await dl.saveAs(OUT);
    return JSON.stringify({saved: OUT, queries: data.rows.length, zero: data.rows.filter(r => r.search_n === 0).map(r => r.q),
      errors: data.rows.filter(r => r.pred_err || r.search_err).map(r => r.q)});
  } finally { await p.close(); }
}
