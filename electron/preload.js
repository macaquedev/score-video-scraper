const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  loadFrames: () => ipcRenderer.invoke('load-frames'),
  saveFrames: (frames, cropValues, orientation) => ipcRenderer.invoke('save-frames', frames, cropValues, orientation),
  previewPdf: (frames, cropValues, orientation) => ipcRenderer.invoke('preview-pdf', frames, cropValues, orientation),
  deleteFrames: (frames) => ipcRenderer.invoke('delete-frames', frames),
  onPdfProgress: (callback) => ipcRenderer.on('pdf-progress', (event, message) => callback(message))
});
