ENTRY(sample)
MEMORY
{
  FLASH (rx) : ORIGIN = 0x10000, LENGTH = 64K
  RAM (rw) : ORIGIN = 0x20000, LENGTH = 8K
  CCMRAM (rw) : ORIGIN = 0x30000, LENGTH = 4K
}
SECTIONS
{
  .text : { *(.text*) } > FLASH
  .data : { *(.data*) } > RAM AT> FLASH
  .bss (NOLOAD) : { *(.bss*) } > RAM
  .ccmram (NOLOAD) : { *(.ccmram*) } > CCMRAM
}
