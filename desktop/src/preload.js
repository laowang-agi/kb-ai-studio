const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('kbDesktop', {
  getCapabilities: () => ipcRenderer.invoke('kb:getCapabilities'),
  publishVideo: (payload) => ipcRenderer.invoke('kb:publishVideo', payload),
  startPublishAccountLogin: (payload) => ipcRenderer.invoke('kb:startPublishAccountLogin', payload),
  getPublishAccountLoginState: (payload) => ipcRenderer.invoke('kb:getPublishAccountLoginState', payload),
  revealPublishAccountLogin: (payload) => ipcRenderer.invoke('kb:revealPublishAccountLogin', payload),
  cancelPublishAccountLogin: (payload) => ipcRenderer.invoke('kb:cancelPublishAccountLogin', payload),
  viewPublishAccountWorks: (payload) => ipcRenderer.invoke('kb:viewPublishAccountWorks', payload),
  getUpdateState: () => ipcRenderer.invoke('kb:getUpdateState'),
  checkForUpdates: () => ipcRenderer.invoke('kb:checkForUpdates'),
  downloadUpdate: () => ipcRenderer.invoke('kb:downloadUpdate'),
  installUpdate: () => ipcRenderer.invoke('kb:installUpdate'),
  getDesktopOperationState: () => ipcRenderer.invoke('kb:getDesktopOperationState'),
  openServerSwitcher: () => ipcRenderer.invoke('kb:openServerSwitcher'),
  onUpdateState: (callback) => {
    if (typeof callback !== 'function') return () => undefined
    const listener = (_event, state) => callback(state)
    ipcRenderer.on('kb:updateState', listener)
    return () => ipcRenderer.removeListener('kb:updateState', listener)
  },
  onPublishAccountLoginState: (callback) => {
    if (typeof callback !== 'function') return () => undefined
    const listener = (_event, state) => callback(state)
    ipcRenderer.on('kb:publishAccountLoginState', listener)
    return () => ipcRenderer.removeListener('kb:publishAccountLoginState', listener)
  },
})

if (typeof window !== 'undefined' && window.location?.protocol === 'file:') {
  contextBridge.exposeInMainWorld('kbServerSetup', {
    getServerConfig: () => ipcRenderer.invoke('kb:getServerConfig'),
    probeServerUrl: (url) => ipcRenderer.invoke('kb:probeServerUrl', url),
    saveAndOpenServerUrl: (url) => ipcRenderer.invoke('kb:saveAndOpenServerUrl', url),
    openCurrentServerUrl: () => ipcRenderer.invoke('kb:openCurrentServerUrl'),
  })
}
