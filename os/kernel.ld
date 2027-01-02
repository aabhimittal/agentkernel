ENTRY(entry)
SECTIONS {
  . = 1M;
  .text   : { *(.multiboot) *(.text*) }
  .rodata : { *(.rodata*) }
  .data   : { *(.data*) }
  .bss    : { *(.bss*) *(COMMON) }
  kernel_end = .;
  /DISCARD/ : { *(.comment) *(.note*) }
}
