export default async function check() {
  const stage = document.getElementById('stage');
  const slides = [...stage.querySelectorAll('.slide')];
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const small = new Set(['src']);   // only the source line (14 px) may be below the 20 px floor
  const report = [];
  const scale = stage.getBoundingClientRect().width / 1200;
  const sr = () => stage.getBoundingClientRect();
  function hidden(el){ for (let e=el; e && e!==stage; e=e.parentElement){ if (e.classList && e.classList.contains('off')) return true; } return false; }
  function smallOK(el){ for (let e=el; e && e!==stage; e=e.parentElement){ if (e.classList) for (const c of e.classList) if (small.has(c)) return true; } return false; }
  for (let i=0;i<slides.length;i++){
    const s=slides[i];
    for (let k=0;k<=s.steps;k++){
      location.hash = '#'+(i+1)+(k?'.'+k:''); await sleep(700);
      const R=sr(); const boxes=[];
      const walker=document.createTreeWalker(s, NodeFilter.SHOW_TEXT);
      let n; const seen=new Set();
      while((n=walker.nextNode())){
        if(!n.textContent.trim()) continue;
        const el=n.parentElement; if(hidden(el)) continue;
        if (el.closest('title,desc,style,script')) continue;
        const fs=parseFloat(getComputedStyle(el).fontSize);
        if(fs<20 && !smallOK(el)) report.push(`S${i+1}.${k} small ${fs}px: "${n.textContent.trim().slice(0,30)}"`);
        if(fs<14) report.push(`S${i+1}.${k} <14px ${fs}: "${n.textContent.trim().slice(0,30)}"`);
        const rg=document.createRange(); rg.selectNodeContents(n);
        for(const r of rg.getClientRects()){
          const b={x:(r.left-R.left)/scale,y:(r.top-R.top)/scale,w:r.width/scale,h:r.height/scale,el,t:n.textContent.trim().slice(0,24)};
          if(b.w<1) continue;
          if(b.x<-1||b.y<-1||b.x+b.w>1201||b.y+b.h>676) report.push(`S${i+1}.${k} outside stage: "${b.t}" ${b.x|0},${b.y|0},${(b.x+b.w)|0},${(b.y+b.h)|0}`);
          if(b.x+b.w>1144+1 && !el.closest('.counter')) report.push(`S${i+1}.${k} past right margin: "${b.t}" right=${(b.x+b.w)|0}`);
          boxes.push(b);
        }
      }
      for(let a=0;a<boxes.length;a++) for(let c=a+1;c<boxes.length;c++){
        const A=boxes[a],C=boxes[c]; if(A.el===C.el) continue;
        const ox=Math.min(A.x+A.w,C.x+C.w)-Math.max(A.x,C.x), oy=Math.min(A.y+A.h,C.y+C.h)-Math.max(A.y,C.y);
        if(ox>2&&oy>4) report.push(`S${i+1}.${k} overlap: "${A.t}" × "${C.t}" (${ox|0}×${oy|0})`);
      }
      const src=s.querySelector('.src'); if(src && src.scrollWidth>src.clientWidth+1) report.push(`S${i+1} source line too long: ${src.scrollWidth}>${src.clientWidth}`);
      const body=s.querySelector('.body'); const sb=s.getBoundingClientRect();
      [...s.children].forEach(ch=>{ const r=ch.getBoundingClientRect(); if((r.bottom-sb.top)/scale>675.5) report.push(`S${i+1}.${k} child below slide: ${ch.className} bottom=${((r.bottom-sb.top)/scale)|0}`); });
      // body content overflowing body box
      if(body){ const bb=body.getBoundingClientRect(); body.querySelectorAll('*').forEach(e=>{ if(hidden(e)) return; const r=e.getBoundingClientRect(); if(r.height&&(r.bottom-bb.bottom)/scale>2) report.push(`S${i+1}.${k} body overflow: ${e.tagName}.${e.getAttribute('class')||''} by ${((r.bottom-bb.bottom)/scale)|0}px`); }); }
    }
  }
  { const c=document.getElementById('counter'); const fs=parseFloat(getComputedStyle(c).fontSize); if(fs<20) report.push(`counter small ${fs}px`); }
  location.hash='#1';
  window.__check=[...new Set(report)];
  return window.__check.length+' issues\n'+window.__check.join('\n');
}
