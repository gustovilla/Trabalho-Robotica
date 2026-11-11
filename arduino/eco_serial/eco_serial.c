// Eco serial para testar a ligação Raspberry Pi <-> Arduino.
// Devolve cada byte recebido, sem alterar nada. Ao ligar, envia "ECO PRONTO <baud>".
// C puro de AVR (sem o core do Arduino), para compilar no Pi só com avr-gcc:
//   Mega 2560: avr-gcc -mmcu=atmega2560 -DF_CPU=16000000UL -DBAUD=115200 -Os -o eco.elf eco_serial.c
//   Uno/Nano:  avr-gcc -mmcu=atmega328p -DF_CPU=16000000UL -DBAUD=115200 -Os -o eco.elf eco_serial.c
//   avr-objcopy -O ihex -R .eeprom eco.elf eco.hex
// Os registradores da USART0 têm o mesmo nome no ATmega2560 e no ATmega328P.

#include <avr/io.h>
#include <stdio.h>

#ifndef BAUD
#define BAUD 115200
#endif

static void uart_init(void)
{
    // modo U2X (velocidade dupla), o mesmo que o core do Arduino usa: erro de ~2% a 115200
    uint16_t ubrr = (F_CPU / 4 / BAUD - 1) / 2;
    UCSR0A = _BV(U2X0);
    UBRR0H = ubrr >> 8;
    UBRR0L = ubrr & 0xFF;
    UCSR0B = _BV(RXEN0) | _BV(TXEN0);
    UCSR0C = _BV(UCSZ01) | _BV(UCSZ00);  // 8N1
}

static void uart_tx(uint8_t c)
{
    while (!(UCSR0A & _BV(UDRE0)))
        ;
    UDR0 = c;
}

static void uart_print(const char *s)
{
    while (*s)
        uart_tx(*s++);
}

int main(void)
{
    char msg[32];

    uart_init();
    snprintf(msg, sizeof msg, "ECO PRONTO %lu\n", (unsigned long)BAUD);
    uart_print(msg);

    for (;;) {
        if (UCSR0A & _BV(RXC0))
            uart_tx(UDR0);
    }
}
