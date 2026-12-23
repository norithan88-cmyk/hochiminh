const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const src=fs.readFileSync('transit/wordpress-transit.html','utf8').match(/<script>([\s\S]+)<\/script>/)[1];
class E{constructor(t='div'){this.tag=t;this.children=[];this.value='';this.dataset={};this.events={};this.textContent='';} append(...v){this.children.push(...v)} replaceChildren(){this.children=[];this.textContent=''} addEventListener(e,f){this.events[e]=f} fire(e){this.events[e]?.()} after(){} get txt(){return this.textContent+this.children.map(c=>c.txt||'').join(' ')}} 
const names=['from','to','people','mode','bags','sort','status','results','maps','roadmap','grabPanel','km','mins','yen','prices','stations','search','swap','scope','payment','busQuery','busStation','busDirectory'];
const nodes=Object.fromEntries(names.map(n=>[n,new E()]));Object.assign(nodes.people,{value:'1'});nodes.mode.value='all';nodes.bags.value='light';nodes.sort.value='transfer';nodes.scope.value='all';nodes.payment.value='cash';
const examples=['airport,m6','rail,m1','m1,m14'].map(s=>Object.assign(new E('button'),{dataset:{example:s}}));
const root=new E();root.querySelector=q=>nodes[q.match(/"([^"]+)"/)[1]];root.querySelectorAll=()=>examples;
class FakeDate extends Date{constructor(...a){super(...(a.length?a:['2026-12-24T00:00:00Z']))}}
vm.runInNewContext(src,{document:{getElementById:()=>root,createElement:t=>new E(t)},Date:FakeDate,Intl,URLSearchParams,navigator:{}});
assert.equal(nodes.from.children.length,33);assert.equal(nodes.stations.children.length,14);assert.match(nodes.results.txt,/152番 → メトロ1号線/);
nodes.people.value='4';nodes.people.fire('change');assert.match(nodes.results.txt,/28,000 ₫/);
nodes.km.value='8';nodes.mins.value='30';nodes.mins.fire('input');assert.match(nodes.prices.txt,/98,000 ₫/);
nodes.people.value='1';nodes.people.fire('change');assert.match(nodes.prices.txt,/98,000 ₫/);
nodes.people.value='5';nodes.people.fire('change');assert.match(nodes.prices.txt,/6席/);
nodes.bags.value='large';nodes.bags.fire('change');assert.match(nodes.prices.txt,/除外/);
nodes.swap.fire('click');assert.match(nodes.results.txt,/メトロ1号線 → 152番/);assert.equal(nodes.km.value,'');
examples[2].fire('click');nodes.mode.value='metro';nodes.mode.fire('change');assert.match(nodes.results.txt,/13駅先/);
assert.match(nodes.results.txt,/100,000 ₫/);nodes.payment.value='cashless';nodes.payment.fire('change');assert.match(nodes.results.txt,/95,000 ₫/);nodes.from.value='airport3';nodes.to.value='m1';nodes.mode.value='bus';nodes.search.fire('click');assert.match(nodes.results.txt,/109番/);assert.doesNotMatch(nodes.results.txt,/152番/);nodes.from.value='binhan';nodes.to.value='m7';nodes.mode.value='all';nodes.scope.value='all';nodes.search.fire('click');assert.match(nodes.results.txt,/153番/);assert.match(nodes.results.txt,/旧接続情報/);nodes.scope.value='current';nodes.scope.fire('change');assert.doesNotMatch(nodes.results.txt,/153番/);nodes.busQuery.value='153';nodes.busQuery.fire('input');assert.match(nodes.busDirectory.txt,/1路線/);nodes.from.value='m1';nodes.to.value='m1';nodes.to.fire('change');assert.match(nodes.status.txt,/別の場所/);assert.equal(nodes.grabPanel.hidden,true);
console.log('PASS: v2 33 locations, 14 stations, 91-pair matrix sample, cashless, airport T2/T3, old-route filter, directory search, group fares, reverse route, luggage and same-place validation');
