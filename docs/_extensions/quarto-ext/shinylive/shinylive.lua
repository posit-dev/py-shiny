-- Notes:
-- * 2023/10/04 - Barret:
--   Always use `callShinyLive()` to call a shinylive extension.
--   `callPythonShinyLive()` and `callRShinyLive()` should not be used directly.
--   Instead, always use `callShinyLive()`.
-- * 2023/10/04 - Barret:
--   I could not get `error(msg)` to quit the current function execution and
--   bubble up the stack and stop. Instead, I am using `assert(false, msg)` to
--   achieve the desired behavior. Multi-line error messages should start with a
--   `\n` to keep the message in the same readable area.


-- `table` to organize flags to have code only run once.
local hasDoneSetup = { base = false, r = false, python = false, python_version = false }
-- `table` to store `{ version, assets_version }` for each language's extension.
-- If both `r` and `python` are used in the same document, then the
-- `assets_version` for each language must be the same.
local versions = { r = nil, python = nil }
-- Global variable for the codeblock-to-json.js script file location
local codeblockScript = nil
-- Global hash table to store app specific dependencies to avoid calling
-- `quarto.doc.attach_to_dependency()` multiple times for the same dependency.
local appSpecificDeps = {}

-- Display error message and throw error w/ short message
-- @param msg: string Error message to be displayed
-- @param short_msg: string Error message to be thrown
function throw_quarto_error(err_msg, ...)
  n = select("#", ...)
  if n > 0 then
    -- Display any meta information about the error
    -- Add blank lines after msg for line separation for better readability
    quarto.log.error(...)
  else
    quarto.log.error(err_msg .. "\n\n")
  end
  -- Add blank lines after short_msg for line separation for better readability
  -- Use assert(false, msg) to quit the current function execution and
  -- bubble up the stack and stop. Barret: I could not get this to work with `error(msg)`.
  assert(false, err_msg .. "\n")
end

-- Python specific method to call py-shinylive
-- @param args: list of string arguments to pass to py-shinylive
-- @param input: string to pipe into to py-shinylive
function callPythonShinylive(args, input)
  -- Try calling `pandoc.pipe('shinylive', ...)` and if it fails, print a message
  -- about installing shinylive python package.
  local res
  local status, err = pcall(
    function()
      res = pandoc.pipe("shinylive", args, input)
    end
  )

  if not status then
    throw_quarto_error(
      "Error running 'shinylive' command. Perhaps you need to install / update the 'shinylive' Python package?",
      "Error running 'shinylive' command. Perhaps you need to install / update the 'shinylive' Python package?\n",
      "Error:\n",
      err
    )
  end

  return res
end

-- R specific method to call {r-shinylive}
-- @param args: list of string arguments to pass to r-shinylive
-- @param input: string to pipe into to r-shinylive
function callRShinylive(args, input)
  args = { "-e",
    "shinylive:::quarto_ext()",
    table.unpack(args) }

  -- Try calling `pandoc.pipe('Rscript', ...)` and if it fails, print a message
  -- about installing shinylive R package.
  local res
  local status, err = pcall(
    function()
      res = pandoc.pipe("Rscript", args, input)
    end
  )

  if not status then
    throw_quarto_error(
      "Error running 'Rscript' command. Perhaps you need to install / update the 'shinylive' R package?",
      "Error running 'Rscript' command. Perhaps you need to install / update the 'shinylive' R package?\n",
      "Error:\n",
      err
    )
  end

  return res
end

-- Returns decoded object
-- @param language: "python" or "r"
-- @param args, input: see `callPythonShinylive` and `callRShinylive`
function callShinylive(language, args, input, parseJson)
  if input == nil then
    input = ""
  end
  if parseJson == nil then
    parseJson = true
  end

  local res
  -- print("Calling " .. language .. " shinylive with args: ", args)
  if language == "python" then
    res = callPythonShinylive(args, input)
  elseif language == "r" then
    res = callRShinylive(args, input)
  else
    throw_quarto_error("internal - Unknown language: " .. language)
  end

  if not parseJson then
    return res
  end

  -- Remove any unwanted output before the first curly brace or square bracket.
  -- print("res: " .. string.sub(res, 1, math.min(string.len(res), 100)) .. "...")
  local curly_start = string.find(res, "{", 0, true)
  local brace_start = string.find(res, "[", 0, true)
  local min_start
  if curly_start == nil then
    min_start = brace_start
  elseif brace_start == nil then
    min_start = curly_start
  else
    min_start = math.min(curly_start, brace_start)
  end
  if min_start == nil then
    local res_str = res
    if string.len(res) > 100 then
      res_str = string.sub(res, 1, 100) .. "... [truncated]"
    end
    throw_quarto_error(
      "Could not find start curly brace or start brace in " ..
      language .. " shinylive response. Is JSON being returned from the " .. language .. " `shinylive` package?",
      "Could not find start curly brace or start brace in " .. language .. " shinylive response.\n",
      "JSON string being parsed:\n",
      res_str
    )
  end
  if min_start > 1 then
    res = string.sub(res, min_start)
  end


  -- Decode JSON object
  local result
  local status, err = pcall(
    function()
      result = quarto.json.decode(res)
    end
  )
  if not status then
    throw_quarto_error(
      "Error decoding JSON response from `shinylive` " .. language .. " package.",
      "Error decoding JSON response from `shinylive` " .. language .. " package.\n",
      "JSON string being parsed:\n",
      res,
      "Error:\n",
      err
    )
  end
  return result
end

function parseVersion(versionTxt)
  local versionParts = {}
  for part in string.gmatch(versionTxt, "%d+") do
    table.insert(versionParts, tonumber(part))
  end
  local ret = {
    major = nil,
    minor = nil,
    patch = nil,
    extra = nil,
    length = #versionParts,
    str = versionTxt
  }

  if ret.length >= 1 then
    ret.major = versionParts[1]
    if ret.length >= 2 then
      ret.minor = versionParts[2]
      if ret.length >= 3 then
        ret.patch = versionParts[3]
        if ret.length >= 4 then
          ret.extra = versionParts[4]
        end
      end
    end
  end

  return ret
end

-- If verA > verB, return 1
-- If verA == verB, return 0
-- If verA < verB, return -1
function compareVersions(verA, verB)
  if verA.major == nil or verB.major == nil then
    throw_quarto_error("Trying to compare an invalid version: " .. verA.str .. " or " .. verB.str)
  end

  for index, key in ipairs({ "major", "minor", "patch", "extra" }) do
    local partDiff = compareVersionPart(verA[key], verB[key])
    if partDiff ~= 0 then
      return partDiff
    end
  end

  -- Equal!
  return 0
end

function compareVersionPart(aPart, bPart)
  if aPart == nil and bPart == nil then
    return 0
  end
  if aPart == nil then
    return -1
  end
  if bPart == nil then
    return 1
  end
  if aPart > bPart then
    return 1
  elseif aPart < bPart then
    return -1
  end

  -- Equal!
  return 0
end

function ensurePyshinyliveVersion(language)
  -- Quit early if not python
  if language ~= "python" then
    return
  end
  -- Quit early if already completed check
  if hasDoneSetup.python_version then
    return
  end
  hasDoneSetup.python_version = true

  -- Verify that min python shinylive version is met
  pyShinyliveVersion = callShinylive(language, { "--version" }, "", false)
  -- Remove trailing whitespace
  pyShinyliveVersion = pyShinyliveVersion:gsub("%s+$", "")
  -- Parse version into table
  parsedVersion = parseVersion(pyShinyliveVersion)

  -- Verify that the version is at least 0.1.0
  if
      (parsedVersion.length < 3) or
      -- Major and minor values are 0. Ex: 0.0.18
      (parsedVersion.major == 0 and parsedVersion.minor == 0)
  then
    assert(false,
      "\nThe shinylive Python package must be at least version v0.1.0 to be used in a Quarto document." ..
      "\n\nInstalled Python Shinylive package version: " .. pyShinyliveVersion ..
      "\n\nPlease upgrade the Python Shinylive package by running:" ..
      "\n\tpip install --upgrade shinylive" ..
      "\n\n(If you are using a virtual environment, please activate it before running the command above.)"
    )
  end
end

-- Do one-time setup for language agnostic html dependencies.
-- This should only be called once per document
-- @param language: "python" or "r"
function ensureBaseSetup(language)
  -- Quit early if already done
  if hasDoneSetup.base then
    return
  end
  hasDoneSetup.base = true

  -- Find the path to codeblock-to-json.ts and save it for later use.
  local infoObj = callShinylive(language, { "extension", "info" })
  -- Store the path to codeblock-to-json.ts for later use
  codeblockScript = infoObj.scripts['codeblock-to-json']
  -- Store the version info for later use
  versions[language] = { version = infoObj.version, assets_version = infoObj.assets_version }

  -- Add language-agnostic dependencies
  local baseDeps = getShinyliveBaseDeps(language)
  for idx, dep in ipairs(baseDeps) do
    quarto.doc.add_html_dependency(dep)
  end

  -- Add ext css dependency
  quarto.doc.add_html_dependency(
    {
      name = "shinylive-quarto-css",
      stylesheets = { "resources/css/shinylive-quarto.css" }
    }
  )
end

-- Do one-time setup for language specific html dependencies.
-- This should only be called once per document
-- @param language: "python" or "r"
function ensureLanguageSetup(language)
  -- Min version check must be done first
  ensurePyshinyliveVersion(language)

  -- Make sure the base setup is done before the langage setup
  ensureBaseSetup(language)

  if hasDoneSetup[language] then
    return
  end
  hasDoneSetup[language] = true

  -- Only get the asset version value if it hasn't been retrieved yet.
  if versions[language] == nil then
    local infoObj = callShinylive(language, { "extension", "info" })
    versions[language] = { version = infoObj.version, assets_version = infoObj.assets_version }
  end
  -- Verify that the r-shinylive and py-shinylive supported assets versions match
  if
      (versions.r and versions.python) and
      ---@diagnostic disable-next-line: undefined-field
      versions.r.assets_version ~= versions.python.assets_version
  then
    local parsedRAssetsVersion = parseVersion(versions.r.assets_version)
    local parsedPythonAssetsVersion = parseVersion(versions.python.assets_version)

    local verDiff = compareVersions(parsedRAssetsVersion, parsedPythonAssetsVersion)
    local verDiffStr = ""
    if verDiff == 1 then
      -- R shinylive supports higher version of assets. Upgrade python shinylive
      verDiffStr =
          "The currently installed python shinylive package supports a lower assets version, " ..
          "therefore we recommend updating your python shinylive package to the latest version."
    elseif verDiff == -1 then
      -- Python shinylive supports higher version of assets. Upgrade R shinylive
      verDiffStr =
          "The currently installed R shinylive package supports a lower assets version, " ..
          "therefore we recommend updating your R shinylive package to the latest version."
    end

    throw_quarto_error(
      "The shinylive R and Python packages must support the same Shinylive Assets version to be used in the same Quarto document.",
      "The shinylive R and Python packages must support the same Shinylive Assets version to be used in the same Quarto document.\n",
      "\n",
      "Python shinylive package version: ",
      ---@diagnostic disable-next-line: undefined-field
      versions.python.version .. " ; Supported assets version: " .. versions.python.assets_version .. "\n",
      "R shinylive package version:       " ..
      ---@diagnostic disable-next-line: undefined-field
      versions.r.version .. " ; Supported assets version: " .. versions.r.assets_version .. "\n",
      "\n",
      verDiffStr .. "\n",
      "\n",
      "To update your R Shinylive package, run:\n",
      "\tR -e \"install.packages('shinylive')\"\n",
      "\n",
      "To update your Python Shinylive package, run:\n",
      "\tpip install --upgrade shinylive\n",
      "(If you are using a virtual environment, please activate it before running the command above.)\n",
      "\n"
    )
  end

  -- Add language-specific dependencies
  local langResources = callShinylive(language, { "extension", "language-resources" })
  for idx, resourceDep in ipairs(langResources) do
    -- No need to check for uniqueness.
    -- Each resource is only be added once and should already be unique.
    quarto.doc.attach_to_dependency("shinylive", resourceDep)
  end
end

function getShinyliveBaseDeps(language)
  -- Relative path from the current page to the root of the site. This is needed
  -- to find out where shinylive-sw.js is, relative to the current page.
  if quarto.project.offset == nil then
    throw_quarto_error("The `shinylive` extension must be used in a Quarto project directory (with a _quarto.yml file).")
  end
  local deps = callShinylive(
    language,
    { "extension", "base-htmldeps", "--sw-dir", quarto.project.offset },
    ""
  )
  return deps
end

-- =============================================================================
-- Quarto 2 support
-- =============================================================================
-- Quarto 2 does not have `quarto.doc.attach_to_dependency()`, does not support
-- the `serviceworkers` and `meta` fields (or script attributes) of
-- `quarto.doc.add_html_dependency()`, and has no `quarto run` to execute
-- shinylive's `codeblock-to-json.js`. On Quarto 2, this filter collects every
-- shinylive file that the document needs and registers them once, at the end
-- of the document, with APIs that Quarto 2 does have.
local isQuarto2 = quarto.doc.attach_to_dependency == nil

-- Files of the single "shinylive" dependency for the current document.
local q2State = nil
local function q2ResetState()
  q2State = {
    stylesheets = {},
    scripts = {},
    resources = {},
    seen = {},
    serviceworkers = {},
    used = false,
  }
end
q2ResetState()

local function q2AddResource(file)
  if not q2State.seen[file.name] then
    q2State.seen[file.name] = true
    table.insert(q2State.resources, { name = file.name, path = file.path })
  end
end

-- Split a base html dependency from `shinylive extension base-htmldeps` into
-- the parts that Quarto 2 can and cannot register.
local function q2CollectBaseDep(dep)
  for _, sw in ipairs(dep.serviceworkers or {}) do
    table.insert(q2State.serviceworkers, sw)
  end
  for _, file in ipairs(dep.stylesheets or {}) do
    table.insert(q2State.stylesheets, { name = file.name, path = file.path })
    q2State.seen[file.name] = true
  end
  for _, file in ipairs(dep.scripts or {}) do
    -- Scripts need their attributes (`type="module"`), which Quarto 2 drops.
    -- Copy them as plain resources, and write the <script> tags by hand.
    table.insert(q2State.scripts, file)
    q2AddResource(file)
  end
  for _, file in ipairs(dep.resources or {}) do
    q2AddResource(file)
  end
end

local function q2CopyFile(source, destination)
  local input = io.open(source, "rb")
  if input == nil then
    throw_quarto_error("Could not read shinylive file: " .. source)
  end
  local content = input:read("a")
  input:close()
  local output = io.open(destination, "wb")
  if output == nil then
    throw_quarto_error("Could not write shinylive file: " .. destination)
  end
  output:write(content)
  output:close()
end

-- Lua version of shinylive's `codeblock-to-json.js`, without the `#|` options
-- (this filter only needs the files, to find each app's package dependencies).
local function q2ParseCodeblockFiles(text)
  local files = {}
  local current = nil
  local inOptions = true
  local function finish()
    if current ~= nil then
      current.content = table.concat(current.lines, "\n"):gsub("%s+$", "")
      current.lines = nil
      table.insert(files, current)
    end
  end
  for line in (text .. "\n"):gmatch("(.-)\r?\n") do
    if inOptions and line:match("^#|") then
      goto continue
    end
    inOptions = false
    local fileName = line:match("^##%s*file:%s*(.-)%s*$")
    if fileName ~= nil then
      finish()
      current = { name = fileName, type = "text", lines = {} }
      goto continue
    end
    if current == nil then
      current = { name = "app.py", type = "text", lines = {} }
    end
    local fileType = line:match("^##%s*type:%s*(.-)%s*$")
    if fileType ~= nil and #current.lines == 0 then
      current.type = fileType
      goto continue
    end
    table.insert(current.lines, line)
    ::continue::
  end
  finish()
  return files
end

local function q2CodeBlock(el, language)
  ensurePyshinyliveVersion(language)

  if not hasDoneSetup.base then
    hasDoneSetup.base = true
    local infoObj = callShinylive(language, { "extension", "info" })
    versions[language] = { version = infoObj.version, assets_version = infoObj.assets_version }
    for _, dep in ipairs(getShinyliveBaseDeps(language)) do
      q2CollectBaseDep(dep)
    end
  end
  if not hasDoneSetup[language] then
    hasDoneSetup[language] = true
    for _, file in ipairs(callShinylive(language, { "extension", "language-resources" })) do
      q2AddResource(file)
    end
  end

  local appDeps = callShinylive(
    language,
    { "extension", "app-resources" },
    quarto.json.encode(q2ParseCodeblockFiles(el.text))
  )
  for _, file in ipairs(appDeps) do
    q2AddResource(file)
  end
  q2State.used = true
end

-- Register everything that the document's shinylive code blocks need.
local function q2Finish()
  if not q2State.used then
    return
  end
  local language = versions.python and "python" or "r"
  local assetsVersion = versions[language].assets_version

  quarto.doc.add_html_dependency({
    name = "shinylive",
    version = assetsVersion,
    stylesheets = q2State.stylesheets,
    resources = q2State.resources,
  })
  quarto.doc.add_html_dependency({
    name = "shinylive-quarto-css",
    stylesheets = { "resources/css/shinylive-quarto.css" }
  })

  -- The service worker must be at the root of the site.
  for _, sw in ipairs(q2State.serviceworkers) do
    q2CopyFile(sw.source, quarto.project.output_directory .. sw.destination)
  end

  -- Quarto 2 puts a dependency's files in `site_libs/libs/<name>/<version>/`.
  local offset = quarto.project.offset
  local depDir = offset .. "/site_libs/libs/shinylive/" .. assetsVersion .. "/"
  local head = { '<meta name="shinylive:serviceworker_dir" content="' .. offset .. '">' }
  for _, script in ipairs(q2State.scripts) do
    local attribs = ""
    for key, value in pairs(script.attribs or {}) do
      attribs = attribs .. " " .. key .. '="' .. value .. '"'
    end
    table.insert(head, '<script src="' .. depDir .. script.name .. '"' .. attribs .. "></script>")
  end
  quarto.doc.include_text("in-header", table.concat(head, "\n"))
end

return {
  {
    CodeBlock = function(el)
      if not el.attr then
        -- Not a shinylive codeblock, return
        return
      end

      local language
      if el.attr.classes:includes("{shinylive-r}") then
        language = "r"
      elseif el.attr.classes:includes("{shinylive-python}") then
        language = "python"
      else
        -- Not a shinylive codeblock, return
        return
      end
      if isQuarto2 then
        q2CodeBlock(el, language)
      else
        -- Setup language and language-agnostic dependencies
        ensureLanguageSetup(language)

        -- Convert code block to JSON string in the same format as app.json.
        local parsedCodeblockJson = pandoc.pipe(
          "quarto",
          { "run", codeblockScript, language },
          el.text
        )

        -- This contains "files" and "quartoArgs" keys.
        local parsedCodeblock = quarto.json.decode(parsedCodeblockJson)

        -- Find Python package dependencies for the current app.
        local appDeps = callShinylive(
          language,
          { "extension", "app-resources" },
          -- Send as piped input to the shinylive command
          quarto.json.encode(parsedCodeblock["files"])
        )

        -- Add app specific dependencies
        for idx, dep in ipairs(appDeps) do
          if not appSpecificDeps[dep.name] then
            appSpecificDeps[dep.name] = true
            quarto.doc.attach_to_dependency("shinylive", dep)
          end
        end
      end

      if el.attr.classes:includes("{shinylive-python}") then
        el.attributes.engine = "python"
        el.attr.classes = pandoc.List()
        el.attr.classes:insert("shinylive-python")
      elseif el.attr.classes:includes("{shinylive-r}") then
        el.attributes.engine = "r"
        el.attr.classes = pandoc.List()
        el.attr.classes:insert("shinylive-r")
      end
      return el
    end
  },
  {
    Pandoc = function(doc)
      if isQuarto2 then
        q2Finish()
      end
    end
  }
}
