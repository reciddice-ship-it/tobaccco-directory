import csv, io, json, os, re, sys
from urllib.parse import urlsplit, urlunsplit
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

def proxy_config():
    # FDA tarpits the interactive search app when it is reached from a
    # datacenter IP (e.g. GitHub-hosted runners), so route the browser
    # through a residential proxy when FDA_PROXY is set. Accepts a full
    # URL, optionally with inline credentials:
    #   http://user:pass@host:port  or  http://host:port
    raw = (os.environ.get('FDA_PROXY') or '').strip()
    if not raw:
        return None
    if '://' not in raw:
        raw = 'http://' + raw
    parts = urlsplit(raw)
    server = urlunsplit((parts.scheme, parts.hostname + (f':{parts.port}' if parts.port else ''), '', '', ''))
    cfg = {'server': server}
    if parts.username:
        cfg['username'] = parts.username
    if parts.password:
        cfg['password'] = parts.password
    return cfg

URL = 'https://www.accessdata.fda.gov/scripts/searchtobacco/'
HEAD = next(csv.reader(['"Company","Product Name","Category","Sub-Category","Submission Type - Marketing Authority","Date of Action","Order Letter","Decision Summary","Environmental Assessment","FONSI","STN","Associated MRTP","Additional Information","Additional Information Link"']))
def validate(rows, count):
    if len(rows) != count or count < 16000:
        raise ValueError(f'Incomplete search: {len(rows)} of {count}')
    for r in rows:
        if len(r)!=14 or not r[0].strip() or not r[2].strip() or re.search(r'Priya Future Action Date|DeleteTest|STN Test|Alena VTest', r[0], re.I):
            raise ValueError('Malformed or test record: '+str(r[:2]))
    return rows

def parse(data):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = data.decode('cp1252')
    reader = csv.reader(io.StringIO(text,newline=''))
    for line in reader:
        if line[:2] == HEAD[:2]:
            break
    else:
        raise ValueError('Missing FDA header')
    if line not in (HEAD,HEAD[:-1]):
        raise ValueError('Unexpected columns')
    return [r+['']*(14-len(line)) for r in reader if r]

def batch(page, size, previous):
    page.wait_for_function("""([size, previous]) => {
      const rows = [...document.querySelectorAll('#fda_datatable tr')].filter(r=>r.cells.length===13 && r.cells[0].tagName==='TD');
      return rows.length===size && rows[0].innerText!==previous;
    }""",arg=[size,previous])
    return page.locator('#fda_datatable tr').evaluate_all("""rs=>{
      const rows=rs.filter(r=>r.cells.length===13 && r.cells[0].tagName==='TD');
      return [rows[0].innerText,rows.map(r=>{
        const link=c=>c.querySelector('a[href]')?.href||'';
        const values=Array.from(r.cells,(c,i)=> i>=6 && i<=9 ? link(c) : c.innerText.trim().replace(/^—$/,''));
        return [...values,link(r.cells[12])];
      })];
    }""")

def scrape(page):
    for attempt in range(3):
        try:
            page.goto(URL,wait_until='domcontentloaded',timeout=90000)
            break
        except PlaywrightTimeoutError:
            if attempt==2:
                raise
            page.wait_for_timeout(5000)
    page.get_by_role('group',name='Category',exact=True).get_by_role('button').click()
    page.get_by_role('link',name='Check all',exact=True).click()
    page.get_by_role('textbox',name=re.compile('Search Company')).click()
    page.get_by_role('link',name=re.compile('^Search(?: $| .{1,2}$|$)')).click()
    msg=page.get_by_text(re.compile(r'[\d,]+ record\(s\) found')).first.inner_text()
    count=int(re.search(r'[\d,]+',msg)[0].replace(',',''))
    stamp=re.search(r'Content current as of:\s*(\d+/\d+/\d+)',page.locator('body').inner_text(),re.I)
    page.locator('#resultsPerPage').select_option(label='50')
    first, rows=batch(page,50,'')
    try:
        page.get_by_role('button',name=re.compile('Export Results to Excel')).click()
        with page.expect_download(timeout=90000) as d:
            page.get_by_role('button',name='Export Results',exact=True).click()
        exported=validate(parse(d.value.path().read_bytes()),count)
        keys={tuple(r[i].strip() for i in (0,1,5,10)) for r in exported}
        if not all(tuple(r[i] for i in (0,1,5,10)) in keys for r in rows):
            raise ValueError('Download disagrees with page one')
        rows=exported
    except Exception as e:
        print('Using FDA result pages:',e,file=sys.stderr)
        seen={first}
        while len(rows)<count:
            page.wait_for_timeout(1000)
            page.locator('a[title="Next Page"]').first.click()
            first,more=batch(page,min(50,count-len(rows)),first)
            if first in seen:
                raise ValueError('Repeated FDA page')
            seen.add(first)
            rows.extend(more)
    validate(rows,count)
    buf=io.StringIO()
    csv.writer(buf,quoting=csv.QUOTE_ALL).writerows([HEAD]+rows)
    return dict(expected=count,asOf=stamp[1] if stamp else None,csvText=buf.getvalue(),rows=[dict(zip(HEAD,r)) for r in rows])

if __name__=='__main__':
    with sync_playwright() as pw:
        proxy=proxy_config()
        b=pw.chromium.launch(proxy=proxy) if proxy else pw.chromium.launch()
        try:
            print(json.dumps(scrape(b.new_page()),ensure_ascii=False))
        finally:
            b.close()
