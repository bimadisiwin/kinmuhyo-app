(() => {
  const title = "【ご案内】米倉道場の理念について";
  const body = "保護者の皆様\n\n道場が大切にしている考え方を、あらためて共有します。\n\n━━━━━━━━━━━━━━━━━━━━\n🌱 米倉道場の理念\n━━━━━━━━━━━━━━━━━━━━\n\n武道を、特定の期間に必死に取り組む“競技”としてだけでなく、日々の暮らしに息づく“ライフスタイル”として大切にしています。\n\n身体を強くするだけなら筋トレでもよい。心を鍛えるだけなら坐禅でもよい。知識はオンラインでも得られます。\nそれでも道場には、体験し、経験を共有する「場」としての価値があります。\n\n主体はあくまで本人です。子どもも大人も、自分のペースで、自分の関わり方で続けてほしい。\n未就学児から一般の方まで、多世代が集まる町道場だからこそできるつながりを大切にします。\n\n米倉道場が目指す場は、次のとおりです。\n\n◆ 柔道loverを増やす\n柔道が好き、体を動かすのが好き、道場に来るのが好き——そう思える人を一人でも増やすこと。試合に勝つ人だけでなく、「柔道っていいな」と感じて長く続けられる人を増やしたい。\n\n◆ 柔道の社会化\n勝ち負けだけでなく、礼儀・協調・相手への配慮など、社会の中で生きる力を畳の上で体験できる場にします。\n\n◆ 差別・区別のない道場\nクラス分けは人を格付けするためではなく、稽古の中身とペースを合わせるためです。本人とご家族の希望を大切にします。\n\nそして評価の軸は、次の考えです。\n\n「競技者だけを特別視しない。週1回コツコツと通い礼法を重んじる子も、研究熱心な子も、皆がそれぞれの目標に向かって進む『柔道家』である」\n\n他人との比較ではなく、「1年前の自分と比較してどれだけ成長したか」。これこそが、私たちが最も大切にする評価基準です。\n\nこの理念を、日々の稽古と道場のしくみのなかで大切にしていきます。\n心技体ストライプ制度・Jリーグ・JCリーグなどの制度のご案内は、別の掲示をご覧ください。\n\nご不明点は個別LINEへどうぞ。";
  const titleEl = document.querySelector('input[name="title"]');
  const tSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  tSetter.call(titleEl, title);
  titleEl.dispatchEvent(new Event('input', {bubbles:true}));
  titleEl.dispatchEvent(new Event('change', {bubbles:true}));
  const ta = document.querySelector('textarea[name="content"]');
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(ta, body);
  ta.dispatchEvent(new Event('input', {bubbles:true}));
  ta.dispatchEvent(new Event('change', {bubbles:true}));
  ['ms-opt-1','ms-opt-2','ms-opt-3','ms-opt-4','ms-opt-5'].forEach(id => {
    const c = document.getElementById(id);
    if (c && !c.checked) c.click();
  });
  const pinOn = document.querySelector('input[name="pin_flag"][value="1"]');
  if (pinOn) pinOn.click();
  return {
    title: titleEl.value,
    bodyLen: ta.value.length,
    groups: [...document.querySelectorAll('#selectTeamGroup option:checked')].map(o=>o.textContent.trim()),
    pin: document.querySelector('input[name="pin_flag"]:checked')?.value
  };
})()