-- ============================================================================
-- Keyboard Shortcuts and Lightweight User Commands
-- Migrated from .vimrc lines 207-228
-- ============================================================================

local map = vim.keymap.set
local g = vim.g

-- ============================================================================
-- CLEAR SEARCH HIGHLIGHT
-- ============================================================================

-- ESC ESC to clear search highlighting
map('n', '<Esc><Esc>', ':nohlsearch<CR><Esc>', { silent = true, noremap = true })

-- ============================================================================
-- COLON AND SEMICOLON SWAP (US KEYBOARD)
-- ============================================================================

-- Swap ; and : for US keyboard or when external US keyboard is connected
if g.keyboard_type == 'US' or g.has_external_us_keyboard then
  map('n', ';', ':', { noremap = true })
  map('n', ':', ';', { noremap = true })
  map('v', ';', ':', { noremap = true })
  map('v', ':', ';', { noremap = true })
end

-- ============================================================================
-- SUDO SAVE
-- ============================================================================

-- Save as sudo
vim.api.nvim_create_user_command('Sudow', 'w !sudo tee > /dev/null %', {})

-- ============================================================================
-- MARKDOWN LINK PASTE
-- ============================================================================

vim.api.nvim_create_autocmd('FileType', {
  pattern = 'markdown',
  callback = function()
    map('n', '<leader>ml', function()
      require('utils.markdown_link').paste_as_link()
    end, { buffer = true, noremap = true, desc = 'Paste/convert URL as Markdown link' })
  end,
})

-- ============================================================================
-- MARKDOWN PREVIEW IN MDDOG
-- ============================================================================

-- 右側の tmux / Rex ペインに mdd で表示する (qq からも呼ぶ)。ブラウザ表示は <leader>mp
vim.api.nvim_create_user_command('Mddog', function()
  require('utils.mddog').preview()
end, { desc = 'Preview current Markdown in mddog split' })

-- ============================================================================
-- TRANSLATE TO JAPANESE (Gemini API)
-- ============================================================================

vim.api.nvim_create_user_command('Translate', function(opts)
  if opts.range > 0 then
    require('utils.translate').translate(opts.line1, opts.line2)
  else
    require('utils.translate').translate()
  end
end, { range = true, desc = 'Translate buffer or range to Japanese (Gemini)' })
