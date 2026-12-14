# Stock signed MT6890 boot components must stay paired. Do not route this
# target through generic upstream kernel/sysupgrade image generation.
.PHONY: rg500l world
rg500l:
	+$(MAKE) -C .. all
world: rg500l
