(function () {
  var form = document.getElementById('intake');
  var uid = 0;
  // Every choice list gets an "Other (please specify)" option with its own comment box.
  form.querySelectorAll('.opts').forEach(function (box) {
    var inputs = box.querySelectorAll('input');
    if (!inputs.length) return;
    var name = inputs[0].name, type = inputs[0].type;
    var lab = document.createElement('label');
    lab.innerHTML = '<input type="' + type + '" name="' + name + '" value="Other" data-other-choice="' + name + '"> Other (please specify)';
    box.appendChild(lab);
    var txt = document.createElement('input');
    txt.type = 'text'; txt.placeholder = 'Your own comment'; txt.className = 'other-txt hidden';
    txt.setAttribute('data-other-text', name);
    box.parentNode.insertBefore(txt, box.nextSibling);
  });
  function syncOther() {
    form.querySelectorAll('[data-other-text]').forEach(function (t) {
      var src = form.querySelector('[data-other-choice="' + t.getAttribute('data-other-text') + '"]');
      t.classList.toggle('hidden', !(src && src.checked));
    });
  }
  form.addEventListener('change', syncOther); syncOther();

  function collect() {
    var out = {};
    form.querySelectorAll('input[name], textarea[name]').forEach(function (el) {
      if (!el.name) return;
      if (el.type === 'checkbox') { if (el.checked) (out[el.name] = out[el.name] || []).push(el.value); }
      else if (el.type === 'radio') { if (el.checked) out[el.name] = el.value; }
      else if (el.value.trim() && !el.classList.contains('hidden')) out[el.name] = el.value.trim();
    });
    out.submitted_at = new Date().toISOString();
    return out;
  }
  function asText(d) {
    return Object.keys(d).map(function (k) { var v = d[k]; return k + ': ' + (Array.isArray(v) ? (v.join('; ') || '—') : v); }).join('\n');
  }
  var last = null;
  var extraN = 0;
  document.getElementById('addExtra').addEventListener('click', function () {
    extraN += 1;
    var wrap = document.createElement('div'); wrap.className = 'qn';
    wrap.innerHTML = '<div class="num">+</div><div><textarea name="extra_' + extraN + '" placeholder="Describe what you need"></textarea></div>';
    document.getElementById('extras').appendChild(wrap);
  });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var m = [];
    if (!form.rm_name.value.trim()) m.push('RM full name');
    if (!form.rm_email.value.trim()) m.push('Official Kotak email address');
    var err = document.getElementById('err');
    if (m.length) { err.textContent = 'Please complete: ' + m.join(', '); document.getElementById('summary').classList.add('hidden'); return; }
    err.textContent = '';
    last = collect();
    document.getElementById('out').textContent = asText(last);
    document.getElementById('summary').classList.remove('hidden');
    document.getElementById('summary').scrollIntoView({ behavior: 'smooth' });
  });
  function download(name, text, type) {
    var a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type: type })); a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
  }
  document.getElementById('dlBtn').addEventListener('click', function () { if (last) download('RM_requirements.json', JSON.stringify(last, null, 2), 'application/json'); });
  document.getElementById('txtBtn').addEventListener('click', function () { if (last) download('RM_requirements.txt', asText(last), 'text/plain'); });
  document.getElementById('printBtn').addEventListener('click', function () { window.print(); });
})();
