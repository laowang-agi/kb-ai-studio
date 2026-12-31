const { buildMacAgent } = require('./buildMacAgent')
const { preflightMacPython } = require('./macPython')
const { prepareMacBrowser } = require('./prepareMacBrowser')

function prepareMacRuntime(options = {}) {
  const runtime = preflightMacPython({ ...options, cwd: options.projectDir })
  const sharedOptions = { ...options, preflightResult: runtime }
  return {
    python: runtime.executable,
    browserRoot: prepareMacBrowser(sharedOptions),
    agentPath: buildMacAgent(sharedOptions),
  }
}

if (require.main === module) {
  const output = prepareMacRuntime()
  process.stdout.write(`Prepared macOS runtime with ${output.python}\n`)
}

module.exports = { prepareMacRuntime }
