// Every interaction updates the same selection. Calculations stay in the snapshot.
(() => {
  const sections = {
    Overview: ["Unit", "Day", "Department"],
    Sales: ["Day", "Department", "Service", "Unit", "Weekday"],
    ABV: ["Doctor", "Department", "Day", "Unit", "Bill bands", "Conversions"],
    "Walk-ins": ["Department", "Day", "Unit", "Weekday"],
    COGS: ["Department","Day","Category","Item","Unit"],
    Department: ["Department","Day","Unit","Weekday"],
    Everyone: ["Person"],
    Grooming: ["Groomer", "Day", "Unit", "Bath"],
    Runo: ["Day", "Unit", "Employee", "Hour"]
  };
  const startMonth = last.slice(0, 7) + "-01";
  const initial = {
    site: data.units[0], section: "Overview", from: first > startMonth ? first : startMonth,
    to: last, preset: first > startMonth ? "all" : "mtd", group: "Unit", dept: "",
    people: [], compare: "", view: "Table", sort: "", reverse: true, exclude: "", top: 0
  };
  let state = {...initial};
  
  let revision = 0;
  const units = s => s.site === "Both" ? data.units : [s.site];
  const inRange = (s, day, unit) => day >= s.from && day <= s.to && units(s).includes(unit);
  const ratio = (a, b) => b && a != null ? a / b : null;
  const pct = x => x == null ? "—" : (100 * x).toFixed(1) + "%";
  const num = x => x == null ? "—" : count.format(x);
  const cash = x => x == null ? "—" : money(x);
  const total = (rows, key) => rows.reduce((n, r) => n + Number(r[key] || 0), 0);
  const unique = values => [...new Set(values)].sort();
  const person = (unit, name) => name + " · " + unit;
  const doctors = data.doctors || [];
  const groom = (data.grooming || []).flatMap(([day, unit, staff]) =>
    staff.map(([name, cases, combos]) => [day, unit, name, cases, combos]));
  const groomingSales = new Map((data.groom_sales || []).map(r => [JSON.stringify(r.slice(0, 3)), r.slice(3).map(Number)]));
  const departments = data.departments || [];
  const traffic = data.traffic || [];
  const label = x => ({Saloon:"Grooming", Diagnostic:"Diagnostics", Clinical:"Clinical", "Hospital clinical":"Clinical without retail"}[x] || x);
  const names = s => unique((s.section === "Grooming" ? groom : doctors.concat(departments))
    .filter(([day, unit]) => inRange(s, day, unit)).map(([, unit, name]) => person(unit, name)));
  const deptOptions = s => s.section==="Department" ? unique([...data.categories,...traffic].filter(([d,u,k])=>inRange(s,d,u)&&k!=="All").map(r=>r[2]).concat(data.finance?.daily?["Retail"]:[])) : unique((s.section === "ABV" ? departments : s.section === "Walk-ins" ? traffic : data.categories || [])
    .filter(([day, unit]) => inRange(s, day, unit)).map(r => r[s.section === "ABV" ? 3 : 2]).filter(x => x !== "All"));
  function button(text, action, on) {
    const b = element("button", text);
    b.type = "button";
    if (on !== undefined) b.setAttribute("aria-pressed", String(on));
    b.onclick = action;
    return b;
  }
  function pick(title, choices, selected, change) {
    const control = element("label", title);
    const menu = element("select");
    menu.setAttribute("aria-label", title);
    for (const item of choices) {
      const [value, name] = Array.isArray(item) ? item : [item, label(item)];
      option(menu, value, name);
    }
    menu.value = selected;
    menu.onchange = () => change(menu.value);
    control.append(menu);
    return control;
  }
  function period(preset) {
    const prev = offsetDay(startMonth, -1);
    const yesterday = questionPeriod("yesterday").from;
    const fiscalStart=(Number(last.slice(0,4))-(last.slice(5,7)<"04"?1:0))+"-04-01";
    const dates = {fy:[fiscalStart,last],all:[first,last], latest:[last,last], yesterday:[yesterday,yesterday],
      mtd:[startMonth,last], week:[offsetDay(last,-6),last], month:[prev.slice(0,7)+"-01",prev]};
    const [from,to] = dates[preset] || [state.from,state.to];
    return {preset,from,to};
  }
  function baseline(s) {
    if (s.compare === "Custom") return {...s,from:s.baseFrom,to:s.baseTo};
    if (s.compare === "Prior month") {
      const shift = day => {
        const end = offsetDay(day.slice(0,7)+"-01",-1);
        return end.slice(0,8) + (day.slice(-2) < end.slice(-2) ? day : end).slice(-2);
      };
      return {...s,from:shift(s.from),to:shift(s.to)};
    }
    const distance = s.compare === "Last week" ? 7 : (Date.parse(s.to)-Date.parse(s.from))/86400000+1;
    return {...s,from:offsetDay(s.from,-distance),to:offsetDay(s.to,-distance)};
  }
  function update(patch, note = "") {
    const next = {...state,...patch};
    if (patch.section && patch.section !== state.section) {
      next.costCategory=patch.costCategory||"";
      next.group = patch.group || sections[next.section][0];
      next.people = patch.people || [];
      next.dept = patch.dept || "";
      next.exclude = patch.exclude || "";
      next.top = patch.top || 0;
      next.view = patch.view || "Table";
    }
    if (next.site !== state.site && !patch.people && next.people.length) {
      const options = names(next);
      next.people = next.people.filter(x => options.includes(x));
      if (next.people.length !== state.people.length) note = "Showing staff for " + next.site + ".";
    }
    if (patch.group || patch.section || patch.site || patch.people || patch.dept !== undefined || patch.sort) {
      next.sort = patch.sort || "";
      next.reverse = patch.reverse ?? true;
    }
    state = next;
    revision++;
    byId("feedback").textContent = note;
    render();
  }
  function staffMatch(s, unit, name) {
    return !s.people.length || s.people.includes(person(unit,name));
  }
  function groupKey(s, day, unit, detail) {
    if (s.group === "Unit") return unit;
    if (s.group === "Day") return day;
    if (s.group === "Weekday") return new Date(day+"T00:00:00Z").toLocaleDateString("en-GB",{weekday:"long",timeZone:"UTC"});
    return detail;
  }
  function costRows(s,pool=false) {
    const f=data.finance;
    if(!f?.cost_lines || s.from<startMonth || s.from<f.from || s.to>f.to) return [];
    const detail=["Category","Item"].includes(s.group);
    const rows=new Map();
    function line(day,unit,dept,category,sku,net,cost) {
      if(!inRange(s,day,unit) || (s.dept && s.dept!==dept)) return;
      if(detail && (!category || (s.costCategory && category!==s.costCategory))) return;
      const key=pool?"Combined":({Department:dept,Day:day,Unit:unit,Category:category,Item:sku})[s.group];
      const r=rows.get(key)||{key,cost:0};
      if(!detail) r.net=(r.net||0)+Number(net);
      r.cost+=Number(cost);
      rows.set(key,r);
    }
    if(!detail) {
      for(const [day,u,k,net] of data.categories || []) if(k==="Clinical") line(day,u,k,"","",net,0);
      for(const [day,u,gross,ret] of f.daily) line(day,u,"Product","","",gross-ret,0);
    }
    for(const [d,u,dept,cat,code,name,cost] of f.cost_lines)
      line(d,u,dept,cat,name && name!==code ? name+" · "+code : code,0,cost);
    const result=[...rows.values()];
    const base=total(result,"cost");
    for(const r of result) {
      r.mix=ratio(r.cost,base);
      if(!detail) {
        r.costRate=r.net>0?r.cost/r.net:null;
        r.afterCost=r.net-r.cost;
      }
    }
    return result;
  }
  function costSummary(s) {
    const list=costRows({...s,group:"Department",dept:"",costCategory:""});
    const sum=byId("summary");
    for(const dept of ["Clinical","Product"]) {
      const r=list.find(x=>x.key===dept);
      const card=button("",()=>update({dept,group:"Day",costCategory:"",top:0}));
      card.append(element("small",dept+" COGS"),element("strong",cash(r?.cost)),
        element("span",pct(r?.costRate)+" of "+cash(r?.net)+" net sales"));
      sum.append(card);
    }
    for(const group of ["Category","Item"]) {
      const leaders=rankRows({...s,group,sort:"cost",reverse:true,top:10},costRows({...s,group,costCategory:""}));
      const card=button("",()=>update({group,top:10,costCategory:""}));
      card.append(element("small",group==="Category"?"Top 10 categories":"Top 10 items"),
        element("strong",cash(leaders.length?total(leaders,"cost"):null)),element("span",leaders.length?pct(total(leaders,"mix"))+" of selected costs":"No matching costs"));
      sum.append(card);
    }
  }
  function rowsFor(s, pool = false) {
    if(s.section==="COGS") return costRows(s,pool);
    const map = new Map();
    function add(day, unit, detail, values) {
      if (!inRange(s,day,unit)) return;
      const key = pool ? "Combined" : groupKey(s,day,unit,detail);
      const r = map.get(key) || {key};
      for (const [k,v] of Object.entries(values)) {
        if (v != null) r[k] = (r[k] || 0) + Number(v);
      }
      map.set(key,r);
    }
    if (s.section === "Everyone") {
      const staff=[];
      for (const [section,group,role] of [["ABV","Doctor","Doctor"],["Grooming","Groomer","Groomer"]]) {
        for (const row of rowsFor({...s,section,group,people:[],dept:"",exclude:""})) {
          staff.push({key:role+" · "+row.key,net:row.net,volume:row.cases??row.visits,abv:row.abv,role,staffKey:row.key});
        }
      }
      return staff;
    } else if (s.section === "Department") {
      const matches=k=>(!s.dept || s.dept===k) && k!==s.exclude;
      for (const [d,u,k,net] of data.categories || []) if(matches(k)) add(d,u,k,{net});
      if(matches("Retail")) for(const [d,u,g,r] of data.finance?.daily || []) add(d,u,"Retail",{net:g-r});
      for (const [d,u,k,visits] of traffic) {
        if (s.dept ? k===s.dept : s.group==="Department" ? k!=="All" && matches(k) : k==="All")
          add(d,u,k,{visits});
      }
    } else if (s.section === "Sales" || s.section === "Overview") {
      if (s.group === "Service") {
        for (const [d,u,dept,name,net,qty] of data.items || []) {
          if (!s.dept || s.dept === dept) add(d,u,name,{net,qty});
        }
      } else {
        const all = !s.dept && !s.exclude && s.group !== "Department";
        if (all && data.finance?.daily && data.vet_finance) {
          for (const [d,u,gross,ret] of [...data.vet_finance,...data.finance.daily]) {
            add(d,u,u,{net:Number(gross)-Number(ret),gross,returns:ret});
          }
        } else if (!all) {
          for (const [d,u,dept,net] of data.categories || []) {
            if ((!s.dept || s.dept === dept) && s.exclude !== dept) add(d,u,dept,{net});
          }
          if ((!s.dept || s.dept === "Retail") && s.exclude !== "Retail") {
            for (const [d,u,gross,ret] of data.finance?.daily || []) add(d,u,"Retail",{net:gross-ret});
          }
        }
      }
    } else if (s.section === "Walk-ins") {
      for (const [d,u,dept,visits,linked] of traffic) {
        if (s.dept ? dept !== s.dept : (s.group === "Department" ? dept === "All" : dept !== "All")) continue;
        add(d,u,dept,{visits,linked});
      }
    } else if (s.section === "ABV") {
      if (s.group === "Conversions" || s.conversionSummary) {
        for (const [d,u,name,ip,base,linked,bills] of data.conversions || []) {
          if (staffMatch(s,u,name)) add(d,u,person(u,name),{ip,base,linkedBills:linked,bills});
        }
      } else if (s.group === "Bill bands") {
        for (const [d,u,name,...bands] of data.bands || []) {
          if (staffMatch(s,u,name)) bands.forEach((cases,i) => add(d,u,["Consultation only","₹0–1,000","₹1,001–2,000","₹2,001–4,000","Above ₹4,000"][i],{cases}));
        }
      } else if (s.group === "Department" || s.dept || s.exclude) {
        for (const [d,u,name,dept,net,cases] of departments) {
          if (!staffMatch(s,u,name) || dept === s.exclude || (s.dept && dept !== s.dept)) continue;
          if (!s.dept && ["Hospital clinical","Without diagnostics"].includes(dept)) continue;
          const key = s.group === "Department" ? (s.people.length === 2 ? name+" · "+label(dept) : dept) : person(u,name);
          add(d,u,key,{net,cases});
        }
      } else if (s.group === "Doctor" || s.people.length) {
        for (const [d,u,name,net,cases] of doctors) {
          if (staffMatch(s,u,name)) add(d,u,person(u,name),{net,cases});
        }
      } else {
        for (const [d,u,net,cases] of data.unit_abv || []) add(d,u,u,{net,cases});
      }
    } else if (s.section === "Grooming") {
      for (const [d,u,name,visits,combos] of groom) {
        if (!staffMatch(s,u,name)) continue;
        const [net,baths,...types] = groomingSales.get(JSON.stringify([d,u,name])) || [];
        if (s.group === "Bath") {
          types.forEach((n,i) => add(d,u,["Aloe vera","Oatmeal","Neem","Medicated"][i],{visits,baths:n}));
        } else add(d,u,person(u,name),{visits,combos,net,baths});
      }
    } else if (s.section === "Runo") {
      for (const u of units(s)) {
        const file = availableReports.find(x => x.id === u.toLowerCase()+"-runo");
        const calls = file?.sheets?.find(x => x.name === "MTD Call Details");
        if (!calls?.complete) continue;
        const header = calls.rows.find(row => row[1] === "Call start (IST)") || [];
        const employee = header.findIndex(x => /employee|agent|user name/i.test(x));
        for (const row of calls.rows) {
          const stamp = row[1] || "";
          const type = String(row[2] || "").toLowerCase();
          if (!/^(incoming|missed|outgoing|outbound)$/.test(type)) continue;
          const key = s.group === "Hour" ? stamp.slice(11,13)+":00" : row[employee] || "Unassigned";
          add(stamp.slice(0,10),u,key,{calls:1,incoming:+(type==="incoming"),missed:+(type==="missed"),outgoing:+type.startsWith("out")});
        }
      }
    }
    const rows = [...map.values()];
    const share = s.section === "Runo" ? "calls" : s.group === "Bill bands" ? "cases" : s.section === "Walk-ins" ? "visits" : "net";
    const visitBase = dept => total(traffic.filter(([d,u,k]) => k===dept && inRange(s,d,u)),3);
    const base = s.section === "Walk-ins" && s.group === "Department" ? visitBase("All") : total(rows,share);
    for (const r of rows) {
      if (s.section==="Department" && (missingVisits(s) || (!s.dept && s.group!=="Department" && s.exclude))) r.visits=null;
      r.abv = ratio(r.net,r.cases ?? r.visits);
      if (s.section==="Department" && s.group!=="Department" && !s.dept && !s.exclude) r.abv=null;
      r.ipRate = ratio(r.ip,r.base);
      r.retailRate = ratio(r.linkedBills,r.bills);
      r.mix = ratio(r[share],base);
      r.comboRate = ratio(r.combos,r.visits);
      r.bathRate = ratio(r.baths,r.visits);
      r.answer = ratio(r.incoming,r.incoming+r.missed);
      r.penetration = ratio(r.linked,visitBase("Clinical"));
    }
    return rows;
  }
  const fields = {
    base:["Clinical pet-days",num], ip:["IP",num], ipRate:["IP %",pct],
    bills:["Clinical bills",num], linkedBills:["Linked bills",num], retailRate:["Retail %",pct],
    cost:["COGS",cash],costRate:["COGS %",pct],afterCost:["Sales less COGS",cash],
    net:["Net revenue",cash], gross:["Gross",cash], returns:["Returns",cash], abv:["ABV",cash],
    volume:["Cases / visits",num], cases:["Cases",num], visits:["Visits",num], mix:["Share",pct], linked:["Clinical overlap",num],
    penetration:["Of clinical visits",pct], qty:["Quantity",num], combos:["Combos",num],
    comboRate:["Combo %",pct], baths:["Special baths",num], bathRate:["Bath %",pct],
    incoming:["Answered",num], missed:["Missed",num], outgoing:["Outbound",num],
    calls:["Calls",num], answer:["Answer %",pct]
  };
  const primary = s => s.group==="Conversions" || s.conversionSummary ? "ipRate" : s.group==="Bill bands" ? "cases" : s.group==="Bath" ? "baths" :
    ({COGS:"cost",Department:"net",Everyone:"abv",Sales:"net",Overview:"net",ABV:"abv","Walk-ins":"visits",Grooming:"comboRate",Runo:"calls"})[s.section];
  function drawBars(host, rows, key, onClick) {
    const max = Math.max(1,...rows.map(r => Math.abs(r[key] || 0)));
    for (const r of rows) {
      const line = button("",()=>onClick(r));
      line.className = "barline";
      const track = element("span",undefined,"track");
      const fill = element("span");
      fill.style.width = Math.abs(r[key] || 0)/max*100+"%";
      track.append(fill);
      line.append(element("span",label(r.key)+(r.unit?" · "+r.unit:"")),track,element("strong",fields[key][1](r[key])));
      host.append(line);
    }
  }
  function overview(s, host) {
    const sum = byId("summary");
    const unitsView = section => rowsFor({...s,section,group:"Unit",people:[],dept:"",exclude:""});
    const sales = unitsView("Sales"), abv = unitsView("ABV"), visits = unitsView("Walk-ins");
    const selected = units(s);
    const valid = rows => rows.length === selected.length;
    const target = selected.map(u => Number(data.targets?.[u+"|"+s.to.slice(0,7)]));
    const canTarget = target.every(Boolean) && s.from===s.to.slice(0,7)+"-01";
    const net = valid(sales) ? total(sales,"net") : null;
    function tile(title, value, section, hint, rows, format) {
      const tile = button("",()=>update({section}));
      tile.append(element("small",title));
      if (s.site==="Both") {
        for (const unit of selected) {
          const row=rows.find(r=>r.key===unit);
          const line=element("span",unit,"unit-line");
          line.append(element("b",row ? format(row) : "—"));
          tile.append(line);
        }
        tile.append(element("small","Combined","pool-label"));
      }
      tile.append(element("strong",value),element("span",hint));
      sum.append(tile);
    }
    tile("Net sales",cash(net),"Sales",canTarget && net != null ? pct(net/target.reduce((a,b)=>a+b))+" of monthly target" : "Before GST · after returns",sales,r=>cash(r.net));
    tile("Clinical ABV",cash(valid(abv) ? ratio(total(abv,"net"),total(abv,"cases")) : null),"ABV","Per eligible clinical pet-day",abv,r=>cash(r.abv));
    tile("Walk-ins",num(valid(visits) && !missingVisits(s) ? total(visits,"visits") : null),"Walk-ins","Unique pets per day",visits,r=>missingVisits({...s,site:r.key})?"—":num(r.visits));
    const staff = unitsView("Grooming");
    tile("Combo conversion",pct(valid(staff) ? ratio(total(staff,"combos"),total(staff,"visits")) : null),"Grooming","Across groomer visits",staff,r=>pct(r.comboRate));
    const panels = element("div",undefined,"panels");
    const trend = element("section"), mix = element("section");
    trend.append(element("h2",s.site==="Both"?"Combined daily sales":"Daily sales"),element("small",periodLabel(s.from,s.to)));
    const daily = rowsFor({...s,section:"Sales",group:"Day"}).sort((a,b)=>a.key.localeCompare(b.key));
    const chart = element("div",undefined,"spark");
    const high = Math.max(1,...daily.map(r=>Math.abs(r.net)));
    for(const row of daily) {
      const bar = button("",()=>update({section:"Sales",from:row.key,to:row.key,preset:"custom"}));
      bar.title = dayLabel(row.key)+" · "+cash(row.net);
      bar.setAttribute("aria-label",bar.title);
      const stem = element("span");
      stem.style.height = Math.max(1,Math.abs(row.net)/high*100)+"%";
      bar.append(stem);
      chart.append(bar);
    }
    trend.append(daily.length ? chart : element("p","Daily finance data unavailable."));
    const bounds = element("div",undefined,"bounds");
    bounds.append(element("span",dayLabel(s.from)),element("span",dayLabel(s.to)));
    trend.append(bounds);
    mix.append(element("h2",s.site==="Both"?"Combined revenue by department":"Revenue by department"));
    const byDept = rowsFor({...s,section:"Sales",group:"Department"}).sort((a,b)=>b.net-a.net);
    drawBars(mix,byDept.slice(0,6),"net",r=>update({section:"Sales",dept:r.key,group:"Day"}));
    if (!byDept.length) mix.append(element("p","Department data unavailable."));
    panels.append(trend,mix);
    host.append(panels);
    return {...s,section:"Sales",group:"Unit"};
  }
  function missingVisits(s) {
    return data.missing_visits?.some(([d,u])=>inRange(s,d,u));
  }
  function drill(r) {
    const s = state;
    if(s.section==="COGS" && s.group==="Category") return update({group:"Item",costCategory:r.key,top:10});
    if(s.section==="COGS" && s.group==="Department") return update({dept:r.key,group:"Day",costCategory:"",top:0});
    if (r.staffKey) return update({section:r.role==="Doctor"?"ABV":"Grooming",people:[r.staffKey],group:r.role==="Doctor"?"Department":"Day"});
    if (r.key==="Combined" || data.units.includes(r.key)) return update({site:r.key==="Combined"?"Both":r.key,section:s.section==="Overview"?"Sales":s.section,group:sections[s.section==="Overview"?"Sales":s.section][0]});
    if (s.group==="Day") return update({from:r.key,to:r.key,preset:"custom",group:sections[s.section][0]});
    if (["Doctor","Groomer"].includes(s.group)) {
      return update({people:[r.key],top:0,group:s.section==="ABV"?"Department":"Day"});
    }
    if (s.group==="Department" && s.people.length<2) {
      return update({dept:r.key,group:s.section==="Sales" && r.key!=="Retail" ? "Service" :
        s.section==="ABV" ? "Doctor" : "Day"});
    }
  }
  function rankRows(s,rows) {
    const key = s.sort || (["Day","Hour","Weekday","Bill bands"].includes(s.group) ? "key" : primary(s));
    if (key === "key") rows.sort((a,b)=>a.key.localeCompare(b.key));
    else rows.sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity));
    if (!s.reverse) rows.reverse();
    return s.top ? rows.slice(0,s.top) : rows;
  }
  function displayRows(s) {
    const rows=rowsFor(s);
    if (s.site!=="Both" || s.section==="Everyone") return rankRows(s,rows);
    if (s.group==="Unit") {
      const ordered=data.units.map(key=>rows.find(r=>r.key===key) || {key});
      const combined=rows.length===data.units.length ? rowsFor(s,true)[0] : null;
      return [...(s.sort ? rankRows({...s,top:0},ordered) : ordered),combined || {key:"Combined"}];
    }
    const ranked=rankRows(s,rows);
    if (["Doctor","Groomer","Conversions"].includes(s.group) || s.people.length) return ranked;
    const maps=data.units.map(site=>new Map(rowsFor({...s,site}).map(r=>[r.key,r])));
    return ranked.flatMap(r=>[
      ...data.units.map((unit,i)=>({...maps[i].get(r.key),key:r.key,unit})),
      {...r,unit:"Combined"}
    ]);
  }
  function tableView(s,host) {
    const rows = displayRows(s);
    const split=!!rows[0]?.unit;

    if (!rows.length) {
      host.append(element("p","No verified rows for this selection. Try another date or clear the filter.","notice"));
      return;
    }
    const metric = primary(s);
    const columns = (s.section==="COGS" ? ["net","cost","costRate","afterCost","mix"] : Object.keys(fields)).filter(k => (rows.some(r=>r[k]!=null) || (k==="costRate" && s.section==="COGS" && rows.some(r=>r.net!=null)) || (s.section==="Department" && ["net","visits","abv"].includes(k))) &&
      !(k==="penetration" && s.group!=="Department"));
    if (s.people.length===2 && rows.length===2 && ["Doctor","Groomer"].includes(s.group)) {
      rows.sort((a,b)=>s.people.indexOf(a.key)-s.people.indexOf(b.key));
    }
    if (s.view==="Bars") {
      drawBars(host,rows,metric,drill);
      return;
    }
    const prev = s.compare ? baseline(s) : null;
    const issue = prev && (s.section==="COGS" && prev.from<startMonth ? "Choose a comparison within this month for COGS." : rangeProblem(prev.from,prev.to));
    if (prev) host.append(element("p",issue || "Compared with "+periodLabel(prev.from,prev.to)+" · "+fields[metric][0],"context"));
    const previous = prev && !issue ? displayRows({...prev,top:0}) : [];
    const compare = previous.length>0;
    const grid = element("table");
    const head = grid.createTHead().insertRow();
    for (const k of ["key",...columns]) {
      const th = element("th");
      const title = k==="key" ? s.group : s.section==="COGS" && k==="mix"?"Cost share":k==="visits" && s.section==="Department" ? "Walk-ins" : fields[k][0];
      th.append(button(title+(s.sort===k ? (s.reverse?" ↓":" ↑"):""),()=>update({sort:k,reverse:s.sort!==k || !s.reverse})));
      head.append(th);
    }
    if (split) head.insertBefore(element("th","Unit"),head.children[1]);
    if (compare) for (const title of ["Previous","Change",fields[metric][1]===pct?"Δ pp":"Change %"]) head.append(element("th",title));
    const body = grid.createTBody();
    const max = Object.fromEntries(columns.map(k=>[k,Math.max(1e-8,...rows.map(r=>r[k]||0))]));
    for (const r of rows) {
      const tr = body.insertRow();
      const title = s.group==="Day" ? dayLabel(r.key) : label(r.key);
      const cell = tr.insertCell();
      if (["Category","Person","Unit","Doctor","Groomer","Day"].includes(s.group) || (s.group==="Department" && s.people.length<2)) cell.append(button(title,()=>drill(r)));
      else cell.textContent = title;
      if (split) tr.insertCell().textContent=r.unit;
      if (r.unit==="Combined" || r.key==="Combined") tr.className="pooled";
      for (const k of columns) {
        const td = tr.insertCell();
        td.textContent = fields[k][1](r[k]);
        if (s.view==="Heatmap" && r[k]!=null) td.style.backgroundColor = "rgba(21,157,127,"+Math.min(.38,.38*Math.max(0,r[k])/max[k])+")";
      }
      if (compare) {
        const key = s.group==="Day" ? offsetDay(r.key,(Date.parse(prev.from)-Date.parse(s.from))/86400000) : r.key;
        const a = previous.find(x=>x.key===key && x.unit===r.unit)?.[metric], b=r[metric];
        const diff = a==null || b==null ? null : b-a;
        tr.insertCell().textContent=fields[metric][1](a);
        tr.insertCell().textContent=fields[metric][1](diff);
        tr.insertCell().textContent=fields[metric][1]===pct ? (diff==null?"—":(diff*100).toFixed(1)) : pct(diff==null?null:ratio(diff,Math.abs(a)));
      }
    }
    const wrap = element("div",undefined,"gridwrap");
    wrap.append(grid);
    host.append(wrap);
    if (s.people.length===2 && rows.length===2 && ["Doctor","Groomer"].includes(s.group)) {
      const [a,b]=rows;
      const delta=columns.filter(k=>!["mix"].includes(k) && a[k]!=null && b[k]!=null).map(k=>{
        const diff=b[k]-a[k];
        return fields[k][0]+" "+(fields[k][1]===pct ? (diff*100).toFixed(1)+" pp" : fields[k][1](diff)+" ("+pct(ratio(diff,Math.abs(a[k])))+")");
      });
      host.append(element("p","Second minus first · "+delta.join("   ·   "),"context"));
    }
  }
  function downloadTable() {
    const lines = [...byId("insights").querySelectorAll("tr")].map(tr=>[...tr.cells].map(cell=>{
      let value=cell.innerText.trim();
      if (/^[=+@-]/.test(value) && !/^-[₹\d]/.test(value)) value="'"+value;
      return '"'+value.replaceAll('"','""')+'"';
    }).join(","));
    if (!lines.length) return;
    const url=URL.createObjectURL(new Blob(["\uFEFF"+lines.join("\r\n")],{type:"text/csv;charset=utf-8"}));
    const link=element("a");
    link.href=url;
    link.download=[state.site,state.section,state.from,state.to].join("_")+".csv";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function toolbar(s) {
    const bar=byId("toolbar");
    bar.replaceChildren();
    if (s.section==="COGS") {
      bar.append(pick("Department",[["","Clinical + Product"],"Clinical","Product"],s.dept,dept=>update({dept,costCategory:""})));
      if(["Category","Item"].includes(s.group))
        bar.append(pick("Show",[["10","Top 10"],["0","All"],...(![0,10].includes(s.top)?[[String(s.top),"Top "+s.top]]:[])],String(s.top),n=>update({top:Number(n),sort:"cost",reverse:true})));
    }
    const teams=["ABV","Grooming","Everyone"];
    if(teams.includes(s.section)) bar.append(pick("Department",[["ABV","Doctors"],["Grooming","Groomers"],["Everyone","Everyone"]],s.section,section=>update({section})));
    if(s.section!=="Overview" && s.section!=="Everyone") {
      bar.append(pick("Group by",sections[s.section],s.group,group=>update({group,costCategory:"",top:s.section==="COGS" && ["Category","Item"].includes(group)?10:0,dept:["Bill bands","Conversions"].includes(group)?"":s.dept})));
      if (["Sales","Walk-ins","ABV","Department"].includes(s.section) && !["Bill bands","Conversions"].includes(s.group)) {
        const choices = deptOptions(s);
        if (s.section==="Sales" && data.finance?.daily) choices.push("Retail");
        if (s.dept && !choices.includes(s.dept)) choices.push(s.dept);
        bar.append(pick(s.section==="ABV"?"Clinical breakdown":"Department",[["","All departments"],...choices],s.dept,dept=>update({dept,exclude:"",top:0,
          group:s.section==="Department" ? (dept?"Day":"Department") : dept==="Retail" && s.group==="Service" ? "Day" : s.group})));
      }
      if (["Grooming","ABV"].includes(s.section)) {
        const staff = unique([...names(s), ...s.people]);
        const role=s.section==="Grooming"?"Groomer":"Doctor";
        bar.append(pick(role,[["","All staff"],...staff],s.people[0]||"",name=>update({people:name?[name]:[],top:0})));
        if (s.people[0]) bar.append(pick("Compare with",[["","Choose staff"],...staff.filter(x=>x!==s.people[0])],s.people[1]||"",
          name=>update({people:[s.people[0],name].filter(Boolean),group:role,top:0})));
      }
    }
    bar.append(pick("Compare",[["","No comparison"],"Prior period","Prior month","Last week","Custom"],s.compare,compare=>{
      const prev=baseline({...s,compare:"Prior period"});
      update({compare,baseFrom:prev.from,baseTo:prev.to});
    }));
    if (s.compare==="Custom") {
      for (const k of ["baseFrom","baseTo"]) {
        const field=element("input");
        field.type="date";
        field.setAttribute("aria-label",k==="baseFrom"?"Comparison start":"Comparison end");
        field.value=s[k];
        field.onchange=()=>update({[k]:field.value});
        bar.append(field);
      }
    }
    if (s.section!=="Overview") bar.append(pick("View",["Table","Bars","Heatmap"],s.view,view=>update({view})));
    if (s.top || s.exclude || s.dept || s.costCategory || s.people.length) bar.append(button("Clear filters",()=>update({costCategory:"",people:[],top:0,dept:"",exclude:"",group:sections[s.section][0]})));
    if (s.view!=="Bars") bar.append(button("Export CSV",downloadTable));
  }
  function render() {
    const s=state;
    byId("freshness").textContent="Data through "+dayLabel(last);
    byId("sites").replaceChildren(...[...data.units,"Both"].map(site=>button(site,()=>update({site}),site===s.site)));
    byId("sections").replaceChildren(...Object.keys(sections).filter(k=>!["Grooming","Everyone"].includes(k)).map(section=>button(section,()=>update({section}),s.section===section || (section==="ABV" && ["Grooming","Everyone"].includes(s.section)))),button("More",()=>advanced()));
    byId("period").querySelector('[value="fy"]').disabled=period("fy").from<first;
    byId("period").value=s.preset;
    byId("fromDate").value=s.from;
    byId("toDate").value=s.to;
    const host=byId("insights");
    host.replaceChildren();

    byId("summary").replaceChildren();
    toolbar(s);
    const error=rangeProblem(s.from,s.to);
    if (error) return host.append(element("p",error+" Available range "+periodLabel(first,last)+".","notice"));
    if (s.section==="Walk-ins" && missingVisits(s)) return host.append(element("p","Pet identification is incomplete for the selected dates.","notice"));
    if (s.section==="COGS") {
      if (!data.finance?.cost_lines) return host.append(element("p","Cost detail unavailable for this snapshot.","notice"));
      if (s.from<startMonth) return host.append(element("p","COGS is available for this month only. Choose Month to date or a date within it.","notice"));
      costSummary(s);
    }
    if (s.section==="Overview") {
      const unitView=overview(s,host);
      host.append(element("h2","Unit performance"));
      tableView(unitView,host);
      return;
    }
    const title=element("h2",({Grooming:"Groomer ABV",Everyone:"All staff ABV",ABV:"Doctor ABV"}[s.section]||s.section)+" · "+s.site);
    const desc = {
      COGS:(s.costCategory?s.costCategory+" · ":"")+(["Category","Item"].includes(s.group)?
        "Ranked by cost before tax. Share uses all matching costs before the ranking limit. Categories use Item Master, then KOM. Returns cannot be matched reliably by category.":
        "Clinical uses mapped 3218 consumables against net Clinical sales. Product uses 3123 Cost WOT against retail sales less 3126 returns. Exported costs are unchanged. VOW excluded."),
      Department:"Net revenue per department walk-in. A pet can visit several departments. Retail has no pet count. Select a department for its daily ABV."+(missingVisits(s)?" Incomplete pet identification. Counts and ABV withheld.":""),
      Everyone:"Doctor ABV uses eligible clinical cases. Groomer ABV uses groomer visits. Select a name for detail.",
      Sales:"Net of returns, before GST. Service detail covers VetBuddy.",
      ABV:s.group==="Conversions"?"IP uses clinical pet-days. Retail conversion uses matched clinical bills. Ambiguous matches are excluded.":
        s.group==="Bill bands"?"Clinical invoice distribution. Consultation-only bills are shown separately.":
        s.dept || s.group==="Department" || s.exclude ? "Department cases count each doctor’s distinct net pet-days. Departments can overlap." :
        "Clinical revenue including linked retail per eligible pet-day. Vaccinations excluded.",
      "Walk-ins":"Unique eligible pet-days per unit. A pet can visit multiple departments on the same day.",
      Grooming:"Combo and special bath rates use groomer visits. Baths use named services.",
      Runo:"Verified MTD call rows. Answer rate uses answered and missed inbound calls."
    };
    host.append(title,element("p",[desc[s.section],s.top?"Top "+s.top:"",s.exclude?"Excluding "+label(s.exclude):""].filter(Boolean).join(" · "),"context"));
    if (s.site==="Both" && (["Doctor","Groomer","Conversions"].includes(s.group) || (s.people.length && s.group!=="Unit"))) {
      host.append(element("h3","Unit performance"));
      tableView({...s,conversionSummary:s.group==="Conversions",group:"Unit",view:"Table",sort:"",top:0},host);
      host.append(element("h3",s.group+" detail"));
    }
    tableView(s,host);
    if (s.section==="Runo") {
      for (const u of units(s)) {
        const report=availableReports.find(x=>x.id===u.toLowerCase()+"-runo");
        const calls=report?.sheets?.find(x=>x.name==="MTD Call Details");
        if (!calls?.complete || s.from<report.date.slice(0,7)+"-01" || s.to>report.date ||
            calls.rows.some(row=>row[0]?.startsWith("Unavailable source dates:") && (row[0].match(/\d{4}-\d\d-\d\d/g)||[]).some(d=>d>=s.from&&d<=s.to))) {
          host.append(element("p",u+" · Partial call coverage. Only available records are shown.","notice"));
        }
        if (report && s.from===s.to && report.date===s.to) {
          const summary=report.sheets?.find(x=>x.name==="Summary")?.rows || [];
          const cb=summaryFields(summary,"No callback found","Total");
          if (Object.keys(cb).length) host.append(element("p",u+" · Callback attempts "+(cb.Attempted??"—")+" · Connected "+(cb.Connected??"—")+" · No callback "+(cb["No callback found"]??"—")));
        }
        if(report) host.append(button("Open "+u+" Runo",()=>{advanced("runo");openReport(report.id);}));
      }
    }
  }
  function advanced(intent,query="") {
    byId("explore").hidden=true;
    byId("advanced").hidden=false;
    byId("unit").value=state.site==="Both"?"both":state.site;
    setAnalysis(intent || "net-sales");
    fillPeriod(state.from,state.to);
    syncDoctorControls();
    previousQuestion={intent:byId("metric").value,units:units(state),period:{from:state.from,to:state.to},named:[]};
    apply(query);
  }
  byId("backDashboard").onclick=()=>{
    byId("advanced").hidden=true;
    byId("explore").hidden=false;
    const site=byId("unit").value;
    update({site:site==="both"?"Both":site,from:byId("start").value,to:byId("end").value,preset:"custom"});
  };
  byId("period").onchange=e=>update(period(e.target.value));
  for (const [id,key] of [["fromDate","from"],["toDate","to"]]) {
    byId(id).onchange=e=>update({[key]:e.target.value,preset:"custom"});
  }
  function interpret(raw,plan) {
    const q=questionText(raw);
    if (/^(reset|start over)$/.test(q)) return update({...initial});
    if (/\b(adyar|trichy|velachery|chennai)\b/.test(q)) return warn("This snapshot covers Madurai and Coimbatore.");
    const patch={};
    const sites=questionUnits(q);
    if (/\bboth\b/.test(q) || sites.length===2) patch.site="Both";
    else if (sites.length) patch.site=sites[0];
    else if (plan?.unit) patch.site=plan.unit==="both"?"Both":plan.unit;
    const comparing=/\b(vs|versus|compare|against|comparison|growth)\b/.test(q);
    const fiscal=/\b(fytd|ytd|fy to date|financial year to date)\b/.test(q);
    if(fiscal) Object.assign(patch,period("fy"));
    const dates=fiscal ? null : questionPeriod(q);
    if (dates?.error) return warn(dates.error);
    if (dates?.dates?.length===4) {
      Object.assign(patch,{from:dates.from,to:dates.to,preset:"custom",compare:"Custom",baseFrom:dates.dates[2],baseTo:dates.dates[3]});
    } else if (comparing && /\b(last|previous|prior) (month|mtd|week|period)\b/.test(q)) {
      patch.compare=q.includes("week")?"Last week":q.includes("period")?"Prior period":"Prior month";
      if (/\b(this month|mtd) (vs|versus|against)/.test(q)) Object.assign(patch,period("mtd"));
    } else if (dates?.from) Object.assign(patch,{from:dates.from,to:dates.to,preset:"custom"});
    else if (dates?.scope==="all") Object.assign(patch,period("all"));
    else if (/latest day/.test(q)) Object.assign(patch,period("latest"));
    else if (!fiscal && plan?.from && plan?.to) Object.assign(patch,{from:plan.from,to:plan.to,preset:"custom"});
    const intent=plan?.intent || questionIntent(q);
    const costContext=state.section==="COGS";
    if(intent!=="lab" && (/\bcogs\b|cost of goods sold/.test(q) || intent==="cogs" ||
       (costContext && /clinical|product|retail|categor|items?|department|by day|day[ -]?wise|daily|trend|top \d+|by unit|clear filters|show all/.test(q) && !/abv|doctor|groomer|walk in|runo|dashboard/.test(q)))) {
      patch.section="COGS";
      const clinical=/clinical/.test(q), product=/products?|retail/.test(q);
      if (clinical || product || /all departments|clear filters/.test(q)) {
        patch.dept=clinical===product?"":clinical?"Clinical":"Product";
        patch.costCategory="";
      }
      const n=q.match(/top (\d+|ten)/);
      if(/categor/.test(q)) patch.group="Category";
      else if(/items?|sku/.test(q) || n) patch.group="Item";
      else if(/by day|day[ -]?wise|daily|trend/.test(q)) patch.group="Day";
      else if(/unit[ -]?wise|by unit|compare units/.test(q)) patch.group="Unit";
      else if(/department|clear filters/.test(q)) patch.group="Department";
      if(patch.group) {
        patch.top=["Category","Item"].includes(patch.group)?Math.min(100,Number(n?.[1])||10):0;
        patch.costCategory="";
      }
      if(/show all|all categories|all items/.test(q)) patch.top=0;
      if(/heat ?map/.test(q)) patch.view="Heatmap";
      if(/chart|bars/.test(q)) patch.view="Bars";
      if(/table/.test(q)) patch.view="Table";
      return update(patch);
    }
    if (["returns","finance","no-show","lab","delivery","forecast"].includes(intent) || (["sales","review"].includes(intent) && /image|scorecard|report|daily review|unassigned/.test(q))) {
      update(patch);
      return advanced(intent,q);
    }
    if (/overview|dashboard/.test(q)) patch.section="Overview";
    else if (/everyone|all staff|doctors?.*and groomers?|groomers?.*and doctors?/.test(q)) patch.section="Everyone";
    else if (/groomers?|combo|bath/.test(q)) patch.section="Grooming";
    else if ((!/doctor|clinical breakdown/.test(q) && /all departments|department report|department overview/.test(q)) ||
      (state.section==="Department" && !/doctor|runo|groomer|sales by|daily sales/.test(q)) ||
      (/department/.test(q) && !/doctor/.test(q) && state.section!=="ABV")) patch.section="Department";
    else if (/runo|call[s ]|missed|callback/.test(q) || intent==="runo") patch.section="Runo";
    else if (/walk[ -]?ins?|footfall|penetration/.test(q)) patch.section="Walk-ins";
    else if (/groomer|combo|bath|grooming performance|grooming abv/.test(q) || intent==="groom-leaders") patch.section="Grooming";
    else if (/doctor|consultation only|only consultation|invoice bands|ip conversion|retail conversion|\bdr\b|bill bands|caseload/.test(q) || (/abv/.test(q) && state.section!=="Grooming") || ["doctor","doctor-leaders","unit-abv"].includes(intent)) patch.section="ABV";
    else if (/sales|revenue|service/.test(q) || intent==="net-sales") patch.section="Sales";
    const section=patch.section || state.section;
    const base={...state,...patch,section};
    const groupNames={Day:/day[ -]?wise|daily trend|by day|date[ -]?wise|trend/,Weekday:/weekday/,
      Department:/departments?|dept\b|strength|breakdown|break it down|where.*difference/,
      Unit:/unit[ -]?wise|by unit|compare units|unit abv/,Service:/service[ -]?wise|by service|top.*services/,
      "Bill bands":/buckets?|bill bands|invoice bands|only consultation|consultation only/,Conversions:/conversion|ip admissions?|retail links/,Bath:/bath/,Hour:/hour/,Employee:/employee|agent/,Doctor:/doctor[ -]?wise|by doctor|per doctor/,Groomer:/by groomer|groomer[ -]?wise/};
    for (const [key,pattern] of Object.entries(groupNames)) {
      if (sections[section].includes(key) && pattern.test(q)) {patch.group=key;break;}
    }
    if (section==="ABV" && !patch.group && sites.length===2 && !/doctor/.test(q)) patch.group="Unit";
    if (/all doctors|all groomers|all staff/.test(q)) Object.assign(patch,{people:[],top:0,group:sections[section][0]});
    if (/all departments|include diagnostics|clear filters/.test(q)) Object.assign(patch,{dept:"",exclude:"",top:0});
    const dept=deptOptions(base).find(x=>q.includes(questionText(label(x))) || q.includes(questionText(x)));
    if (dept && !/all departments|include diagnostics/.test(q) && !(dept==="Clinical" && /clinical abv/.test(q))) {
      const excluding=/exclude|without|remove/.test(q);
      if (excluding && section==="ABV" && dept==="Diagnostic") {
        Object.assign(patch,{dept:"Without diagnostics",exclude:"Diagnostic"});
      } else Object.assign(patch,{dept:excluding?"":dept,exclude:excluding?dept:""});
    }
    if(section==="Department" && patch.dept && !patch.group) patch.group="Day";
    if(section==="Department" && /all departments/.test(q)) patch.group="Department";
    if (section==="ABV" || section==="Grooming") {
      const candidates=names(base);
      const mentions=candidates.filter(x=>{
        const name=questionText(x.split(" · ")[0]).replace(/^dr /,"");
        return usesDoctor(q,{name});
      });
      if (mentions.length>2 || (mentions.length===2 && mentions[0].split(" · ")[0]===mentions[1].split(" · ")[0] && !comparing)) return warn("Several people match. Choose the staff member from the list.");
      if (mentions.length) {
        patch.people=mentions.length===1 && state.people.length===1 && comparing ? unique([...state.people,...mentions]) : mentions;
        patch.top=0;
        if (!patch.group) patch.group=sections[section][0];
      } else if (/\bdr\s+\w+/.test(q)) return warn("I couldn't match that doctor in the selected unit and dates.");
      if (/cases|busiest|volume/.test(q)) patch.sort=section==="ABV"?"cases":"visits";
      if (/highest abv|best abv/.test(q)) patch.sort="abv";
    }
    if (section==="ABV" && /compare|versus|vs/.test(q) && /units|madurai.*coimbatore|coimbatore.*madurai/.test(q) && !/doctor|dr /.test(q)) {
      Object.assign(patch,{site:"Both",group:"Unit",people:[],top:0});
    }
    if (/show all|clear filters/.test(q)) Object.assign(patch,{people:[],dept:"",exclude:"",top:0});
    const top=q.match(/\btop (two|three|five|ten|\d+)\b/);
    if (top) {
      const n=({two:2,three:3,five:5,ten:10})[top[1]] || Number(top[1]);
      patch.top=n;
      if (comparing && n===2 && ["ABV","Grooming"].includes(section)) {
        const group=sections[section][0];
        const s={...base,...patch,group,people:[],dept:section===state.section?(patch.dept??state.dept):"",sort:patch.sort || (section===state.section?state.sort:""),reverse:true};
        const ranked=rankRows(s,rowsFor(s));
        if (ranked.length<2) return warn("There aren't two eligible staff members for that selection.");
        Object.assign(patch,{group,people:ranked.map(x=>x.key),top:0});
      }
    }
    if (/heat ?map/.test(q)) patch.view="Heatmap";
    if (/chart|bars/.test(q)) patch.view="Bars";
    if (/table/.test(q)) patch.view="Table";
    if (/clear comparison/.test(q)) patch.compare="";
    if (!Object.keys(patch).length) {
      if (!plan && document.querySelector('meta[name="sanchu-local-ai"]')) return askModel(raw);
      return warn("Try “by department”, “compare the top two doctors” or “same for Coimbatore”.");
    }
    update(patch);
  }
  function warn(message) { byId("feedback").textContent=message; }
  async function askModel(raw) {
    const version=revision;
    const context={unit:state.site==="Both"?"both":state.site,from:state.from,to:state.to,
      intent:({ABV:"doctor-leaders",Grooming:"groom-leaders",Runo:"runo"})[state.section] || "net-sales"};
    try {
      const response=await fetch("/interpret",{method:"POST",credentials:"same-origin",
        headers:{"Content-Type":"application/json","X-Portal-Token":document.querySelector('meta[name="sanchu-local-ai"]').content},
        body:JSON.stringify({question:raw,context,latest:last})});
      if (!response.ok) throw Error();
      const plan=await response.json();
      if (version===revision) interpret(raw,plan);
    } catch {
      if (version===revision) warn("Question interpretation is unavailable. Select a grouping or try a shorter follow-up.");
    }
  }
  byId("queryForm").onsubmit=event=>{
    event.preventDefault();
    const input=byId("query");
    const raw=input.value.trim();
    if (!raw) return;
    revision++;
    input.value="";
    interpret(raw);
  };
  render();
})();
