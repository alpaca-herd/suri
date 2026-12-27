// Test driver only. The shipped document is opened from disk with page JS disabled.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { chromium, firefox } from 'playwright'

const dir = resolve('.cache/browser')
mkdirSync(dir, { recursive:true })
const python = process.env.PYTHON || (existsSync('.venv/bin/python') ? '.venv/bin/python' : 'python3')
const pagePath = resolve('web/alpine.html')
const hash = data => createHash('sha256').update(data).digest('hex')
const source = readFileSync(pagePath,'utf-8')
assert(!/<script\b|\son[a-z]+=[^>]|WebAssembly/i.test(source))
const fonts = [...source.matchAll(/url\(data:font\/ttf;base64,([a-zA-Z0-9+/=]+)\)/g)]
const digests = fonts.map(m => hash(Buffer.from(m[1],'base64')))
const filenames = ['Counters.ttf','MuslRV.ttf','KernelEntry.ttf','EarlyBoot.ttf']
// Total sizes of the three official device trees, which the guest code returns in a0.
const trees = Object.values(JSON.parse(readFileSync('data/alpine-fdt.json','utf8')).devices)
  .map(d=>'FDT '+d.bytes.toString(16).toUpperCase().padStart(8,'0'))
assert.equal(trees.length,3)
assert.deepEqual(digests, filenames.map(f=>hash(readFileSync('fonts/'+f))))

// Dedicated negative/segmentation controls, never loaded by the deliverable.
const styles = source.match(/<style>(.*?)\* \{/s)[1]
const controlPath = join(dir,'controls.html')
writeFileSync(controlPath,'<!doctype html><meta charset="utf-8"><style>'+styles+
  'body{font:32px Counters;letter-spacing:0;font-feature-settings:"calt" 1}b{font-weight:400}'+
  'span{display:inline-block;white-space:pre}#off{font-feature-settings:"calt" 0}'+
  '.entry{font-family:Entry}</style>'+
  '<span id="whole">@01RWRW!~</span><br><span id="off">@01RWRW!~</span><br>'+
  '<span id="adjacent"><b>@01RW</b><b>RW!~</b></span><br>'+
  '<span id="split"><span>@01RW</span><span>RW!~</span></span><br>'+
  '<span id="tail">RW!~</span><br>'+
  '<span id="compact" class="entry">K'+'~'.repeat(64)+'7</span><br>'+
  '<span id="regular" class="entry">K'+'_'.repeat(512)+'7</span><br>')

async function run(type,name,options) {
  const browser=await type.launch({headless:true,...options})
  try {
    const context = await browser.newContext({javaScriptEnabled:false,offline:true,
      viewport:{width:1350,height:970}, deviceScaleFactor:1, reducedMotion:'reduce'})
    const page = await context.newPage()
    page.setDefaultTimeout(50000)
    const requests=[], errors=[], snapshots=[]
    page.on('request',r=>{if(/^https?:/i.test(r.url())) requests.push(r.url())})
    page.on('pageerror',e=>errors.push(e.message))
    page.on('console',m=>{if(m.type()==='error') errors.push(m.text().slice(0,200))})
    // Browser permission and page CSP are independent. No eval drives the machine.
    await page.goto(pathToFileURL(pagePath).href)
    const click = id=>page.locator('label[for="'+id+'"]').click()
    const capture = async (id,expected,label=id)=>{
      const node=page.locator('#'+id)
      const path=join(dir,name+'-'+label+'.png')
      const size=await node.evaluate(el=>parseFloat(getComputedStyle(el).fontSize))
      const raw=await node.evaluate(el=>el.value ?? el.textContent)
      await node.screenshot({path})
      assert.equal(await node.evaluate(el=>el.value ?? el.textContent),raw)
      snapshots.push({label, path, size, expected, input:raw.length<100?raw:raw[0]+' + _ × '+(raw.length-2)+' + '+raw.at(-1)})
    }
    const edit=async (id,text,expected,label)=>{
      await page.locator('#e-'+id+' .action').click()
      const input=page.locator('#x-'+id)
      assert(await page.locator('#m-'+id).isChecked())
      await input.fill(text)
      await page.locator('#e-'+id+' .action').click()
      assert(!await page.locator('#m-'+id).isChecked())
      await capture('x-'+id,expected,label)
    }
    await capture('x-lib0','RET F6')
    await page.screenshot({path:join(dir,name+'-desktop.png'),fullPage:true})
    await edit('lib0','@CAlpine|Alpine;~~','RET 00','equal')
    await page.locator('#e-lib0 .reset').click()
    await capture('x-lib0','RET F6','reset')
    for (const [id,value] of [['lib1','RET 00'],['lib2','RET 41'],['lib3','RET 01']]){
      await click('s-'+id)
      await capture('x-'+id,value)
    }
    await edit('lib3','@Dq~','RET 00','nondigit')
    await edit('lib3','@U#7a~'.toUpperCase(),'RET 5A','uppercase')
    await edit('lib3','@M3abc|abd;~','RET FF','subtraction')
    await edit('lib3','@C'+'Z'.repeat(16)+'|'+'Z'.repeat(16)+';~~~~','ERR','window')
    await click('cpu')
    for(const [i,value] of ['OK 1010','OK 01','OK 110','WAIT'].entries()){
      await click('s-cpu'+i)
      await capture('x-cpu'+i,value)
    }
    await edit('cpu3','@xS|LW!..........','WAIT','short')
    await edit('cpu3','@xS|LW!...........','OK 1','enough')
    await edit('cpu3','@L!~','EOF','empty')
    await edit('cpu3','@01RSRS|LWLW!~','OK 10','rewritten')
    await click('s-cpu0')
    await page.setViewportSize({width:390,height:844})
    await page.screenshot({path:join(dir,name+'-mobile.png'),fullPage:true})
    const layout={}
    for (const tab of ['lib','cpu','boot']){
      await click(tab)
      layout[tab]=await page.evaluate(()=>({width:innerWidth,content:document.documentElement.scrollWidth}))
      assert(layout[tab].width>=layout[tab].content)
    }
    await page.setViewportSize({width:1350,height:970})
    // Do not read the output to decide what to input next. All cases are preset.
    await page.locator('#run-kernel summary').click()
    await capture('k7','CALL 7','kernel7')
    await page.screenshot({path:join(dir,name+'-kernel.png'),fullPage:true})
    await click('hart0')
    await capture('k0','CALL 0','kernel0')
    // The same font and the same number of clock ticks. Only the 40 input bytes differ.
    await page.locator('#run-fdt summary').click()
    for (const [i,value] of trees.entries()) {
      await click('board'+i)
      await capture('f'+i,value,'fdt'+i)
    }
    await page.screenshot({path:join(dir,name+'-fdt.png'),fullPage:true})
    await page.setViewportSize({width:390,height:844})
    await page.locator('#f2').scrollIntoViewIfNeeded()
    await page.screenshot({path:join(dir,name+'-fdt-mobile.png')})
    assert(await page.evaluate(()=>innerWidth>=document.documentElement.scrollWidth))
    await page.setViewportSize({width:1350,height:970})
    const visibleFonts=await page.evaluate(()=>Array.from(document.fonts,f=>[f.family,f.status]))
    for (const family of ['Entry','Early'])
      assert(visibleFonts.some(([f,state])=>f===family && state==='loaded'),family)
    const images=JSON.parse(execFileSync(python,['tests/verify_pixels.py'],{
      input:JSON.stringify(snapshots),encoding:'utf8',timeout:30000}))
    await page.goto(pathToFileURL(controlPath).href)
    await page.screenshot({path:join(dir,name+'-controls.png')})
    const widths=await page.evaluate(()=>Object.fromEntries(
      Array.from(document.querySelectorAll('[id]'),e=>[e.id,e.getBoundingClientRect().width])))
    assert.equal(widths.whole,100)
    assert.notEqual(widths.off,100)
    assert.notEqual(widths.split,100)
    assert.equal(widths.regular,80)
    assert.deepEqual(requests,[])
    assert.deepEqual(errors,[])
    console.log(name,browser.version(),images.length,'raster checks',widths)
    return {name,version:browser.version(),host:process.platform+'/'+process.arch,
            offline:true,pageJS:false,network:requests,errors,layout,images,controlWidths:widths}
  }finally{
    await browser.close()
  }
}

// Two separate browsers share nothing, so they can run side by side.
const runs=await Promise.all([[chromium,'Chrome',{channel:'chrome'}],[firefox,'Firefox',{}]]
  .map(([type,name,opt])=>run(type,name,opt)))
writeFileSync('results/browser.json',JSON.stringify({document:hash(source),fonts:Object.fromEntries(
  filenames.map((f,i)=>[f,digests[i]])),runs},null,2)+'\n')
