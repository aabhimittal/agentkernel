SECTIONS {
  . = 0x40000000;
  .text : { LONG(0x474E4952) LONG(start) *(.text*) *(.rodata*) }  /* "RING", then where to start */
  .data : { *(.data*) }
  .bss  : { *(.bss*) *(COMMON) }
  /DISCARD/ : { *(.comment) *(.note*) }
}
