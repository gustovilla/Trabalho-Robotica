// Cinemática do braço (ombro + cotovelo no plano vertical; a base gira esse plano).
// A EQUIPE PREENCHE ESTE ARQUIVO. A interface só chama estas funções e desenha o resultado.
//
// Convenções usadas pela interface:
//   - ombro: ângulo do elo 1 em relação à horizontal, em graus (0 = para frente, 90 = para cima)
//   - cotovelo: ângulo do elo 2 em relação ao elo 1, em graus (0 = alinhado; positivo = sobe)
//   - x_cm: distância horizontal à frente do ombro; z_cm: altura em relação ao ombro
// O mapeamento desses ângulos para o PWM de cada servo (offsets, sentido) também deve ficar aqui
// ou no Arduino, conforme a equipe decidir.

export const BRACO = {
  L1_cm: 17,            // elo 1 (ombro -> cotovelo)
  L2_cm: 16,            // elo 2 (cotovelo -> ponta da ferramenta)
  alturaOmbro_cm: 12,   // altura do eixo do ombro em relação ao chão
  limites: {
    base: [0, 180],
    ombro: [0, 180],
    cotovelo: [-150, 150],
  },
};

// Cinemática direta: ângulos -> posição da ponta {x_cm, z_cm}.
// Retorne null enquanto não estiver implementada (a interface mostra "—").
export function cinematicaDireta(ombroDeg, cotoveloDeg) {
  return null;
}

// Cinemática inversa: posição desejada da ponta -> ângulos {ombro, cotovelo}.
// Retorne null se não houver solução (fora do alcance ou dos limites) ou enquanto não estiver implementada.
export function cinematicaInversa(x_cm, z_cm) {
  return null;
}
