'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {buildSync} = require('esbuild');
const notices = ['ciphers','hashes'].map(name => fs.readFileSync(
  path.join(__dirname,'node_modules','@noble',name,'LICENSE'),'utf8'));
const out=buildSync({entryPoints:['receive.js'],bundle:true,write:false,format:'iife',
  define:{__PERSONAL__:String(process.argv[2]==='--personal')},
  platform:'browser',target:'chrome98',minify:true,legalComments:'inline',
  banner:{js:'/*!\n'+notices.join('\n')+'\n*/'}});
process.stdout.write(out.outputFiles[0].text);
