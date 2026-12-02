(() => {
  const catalog = window.OceanClassroomDates;
  if (catalog.stage === "private-qa") {
    document.addEventListener("DOMContentLoaded", () => { document.title = "内部核验 · " + document.title; }, {once:true});
  }
  const days = Object.keys(catalog.days).sort();
  const months = [...new Set(days.map(day => day.slice(0, 7)))];
  const controls = new Map();
  const available = day => Object.hasOwn(catalog.days, day);
  const button = (label, text) => {
    const element = document.createElement("button");
    element.type = "button";
    element.className = "btn";
    element.setAttribute("aria-label", label);
    element.textContent = text;
    return element;
  };
  function next(day, direction) {
    const index = days.indexOf(day);
    return index < 0 ? undefined : days[index + direction];
  }
  function openCalendar(day, choose) {
    const dialog = document.createElement("dialog");
    dialog.className = "classroom-calendar";
    dialog.setAttribute("aria-label", "选择数据日期");
    if (catalog.stage === "private-qa") {
      const title = document.createElement("strong");
      title.textContent = "内部核验日期";
      dialog.append(title);
    }
    const month = document.createElement("select");
    month.setAttribute("aria-label", "月份");
    for (const value of months) month.add(new Option(value, value));
    month.value = available(day) ? day.slice(0, 7) : catalog.default_day.slice(0, 7);
    const grid = document.createElement("div");
    grid.className = "calendar-grid";
    function render() {
      const first = new Date(month.value + "-01T00:00:00Z");
      const length = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
      grid.replaceChildren();
      for (const weekday of "一二三四五六日") {
        const label = document.createElement("span");
        label.textContent = weekday;
        grid.append(label);
      }
      for (let i = 0; i < (first.getUTCDay() + 6) % 7; i++) grid.append(document.createElement("span"));
      for (let i = 1; i <= length; i++) {
        const value = month.value + "-" + String(i).padStart(2, "0");
        const date = button(value, i);
        date.dataset.date = value;
        date.disabled = !available(value);
        if (value === day) date.setAttribute("aria-current", "date");
        date.onclick = () => { dialog.close(); choose(value); };
        grid.append(date);
      }
    }
    month.onchange = render;
    const close = button("关闭日历", "关闭");
    close.onclick = () => dialog.close();
    dialog.append(month, grid, close);
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    render();
    document.body.append(dialog);
    dialog.showModal();
  }
  function set(id, day) {
    const control = controls.get(id);
    if (!control) return;
    control.day = day;
    control.show.textContent = day;
    control.previous.disabled = !next(day, -1);
    control.following.disabled = !next(day, 1);
  }
  function bind(id, choose) {
    const input = document.getElementById(id);
    if (!input || controls.has(id)) return;
    const group = document.createElement("span");
    group.className = "classroom-date";
    group.dataset.calendar = id;
    const previous = button("上一个开放日期", "‹");
    const following = button("下一个开放日期", "›");
    const show = button("选择日期", "");
    show.setAttribute("aria-haspopup", "dialog");
    const control = {previous, following, show};
    controls.set(id, control);
    previous.onclick = () => choose(next(control.day, -1));
    following.onclick = () => choose(next(control.day, 1));
    show.onclick = () => openCalendar(control.day, choose);
    group.append(previous, show, following);
    input.hidden = true;
    // Avoid inserting three new labelable buttons into an existing label.
    (input.closest("label") || input).after(group);
    set(id, available(input.value) ? input.value : catalog.default_day);
  }
  function unavailable(day) {
    const main = document.createElement("main");
    main.className = "unavailable-day";
    const title = document.createElement("h1");
    title.textContent = day + " 尚未开放";
    const choose = button("选择已开放日期", "选择已开放日期");
    choose.onclick = () => openCalendar(catalog.default_day, value => {
      const url = new URL(location.href);
      for (const key of ["revision", "region_rev", "camera", "chart"]) url.searchParams.delete(key);
      url.searchParams.set("day", value);
      location.replace(url);
    });
    main.append(title, choose);
    document.body.replaceChildren(main);
  }
  function areaTools(anchor, apply, coordinates, pick) {
    const group = document.createElement("span");
    group.className = "classroom-date";
    group.setAttribute("aria-label", "海域与半径");
    const cmp = button("对照海域", "对照海域"), main = button("主海域", "主海域");
    cmp.onclick = () => apply({lon:119.125, lat:24.875, radius:50});
    main.onclick = () => apply({lon:124, lat:30, radius:50});
    const radius = document.createElement("select");
    radius.setAttribute("aria-label", "查询半径");
    let current;
    radius.onchange = () => { if (current) apply({...current, radius:Number(radius.value)}); };
    group.append(cmp, main, radius);
    if(!coordinates && catalog.research_areas){
      const samples=document.createElement("select");
      samples.setAttribute("aria-label","研究样本海域");
      samples.add(new Option("研究样本海域",""));
      for(const [id,area] of Object.entries(catalog.research_areas)){
        samples.add(new Option(id+" · "+area.lon+"°E "+area.lat+"°N",id));
      }
      samples.onchange=()=>{
        const area=catalog.research_areas[samples.value];
        if(area)apply({...area,radius:50});
        samples.value="";
      };
      group.append(samples);
    }
    if (coordinates) {
      const edit = button("选择海域", "选择海域");
      const dialog = document.createElement("dialog");
      dialog.innerHTML = '<form><label>经度 <input name="lon" type="number" required min="-180" max="180" step="any"></label> <label>纬度 <input name="lat" type="number" required min="-90" max="90" step="any"></label> <button class="btn" type="submit">应用海域</button> <button class="btn" type="button">取消</button></form>';
      const form = dialog.firstElementChild;
      form.onsubmit = event => { event.preventDefault(); dialog.close(); apply({lon:form.lon.valueAsNumber,lat:form.lat.valueAsNumber,radius:current.radius}); };
      form.querySelector('[type=button]').onclick = () => dialog.close();
      edit.onclick = () => { if(current){form.lon.value=current.lon;form.lat.value=current.lat;dialog.showModal();} };
      document.body.append(dialog);
      const pinpoint = button("图上选点", "图上选点");
      pinpoint.onclick = () => pick();
      group.append(edit, pinpoint);
    }
    anchor.after(group);
    return scope => {
      current = scope;
      for (const [b, lon, lat] of [[cmp,119.125,24.875], [main,124,30]])
        b.setAttribute("aria-pressed", String(scope.lon===lon && scope.lat===lat && scope.radius===50));
      const sizes = [...new Set([10,50,100,scope.radius])].sort((a,b)=>a-b);
      radius.replaceChildren(...sizes.map(size => new Option(size+" km",size)));
      radius.value = scope.radius;
    };
  }
  function legacyArea(id){
    if(id==="comparison")return {lon:119.125,lat:24.875,radius:50};
    if(!id || id==="main")return {lon:124,lat:30,radius:50};
    if(catalog.research_areas?.[id])return {...catalog.research_areas[id],radius:50};
    if(id.startsWith("q:")){
      const [lon,lat,radius]=id.slice(2).split(",").map(Number);
      if(Number.isFinite(lon) && Math.abs(lon)<=180 && Number.isFinite(lat) && Math.abs(lat)<=90 && [10,20,30,50,100].includes(radius))return {lon,lat,radius};
    }
    return null;
  }
  window.OceanCalendar = {available, bind, set, next, unavailable, areaTools, legacyArea, days,
    defaultDay:catalog.default_day, adapter:day => catalog.days[day]?.forecast};
})();
