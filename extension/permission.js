navigator.mediaDevices.getUserMedia({ audio: true }).then((s) => {
  s.getTracks().forEach((t) => t.stop());
  document.getElementById('status').textContent = 'Done. You can close this tab and go back to the side panel.';
}).catch((e) => {
  document.getElementById('status').textContent = 'Not allowed (' + e.name + '). Allow the microphone for this extension in Chrome settings, then reload this page.';
});
