const previewScene=document.getElementById('preview-scene');
const previewTheme=document.getElementById('preview-theme');
const previewSize=document.getElementById('preview-size');
function updatePreview(){
  const compact=previewSize.value==='compact'&&['completed','followup','parallel','waiting'].includes(previewScene.value);
  const image=`../../artifacts/product-v02/webkit-${compact?'compact-':''}${previewScene.value}-${previewTheme.value}.png`;
  const description=`${previewScene.selectedOptions[0].text} · ${previewTheme.selectedOptions[0].text} · ${compact?'紧凑窗口':'常规窗口'}`;
  document.getElementById('preview-image').src=image;
  document.getElementById('preview-image').alt=description+'的完整界面';
  document.getElementById('preview-original').href=image;
  document.getElementById('preview-caption').textContent=description;
  document.getElementById('preview-size-note').hidden=previewSize.value!=='compact'||compact;
}
for(const select of [previewScene,previewTheme,previewSize])select.addEventListener('change',updatePreview);
