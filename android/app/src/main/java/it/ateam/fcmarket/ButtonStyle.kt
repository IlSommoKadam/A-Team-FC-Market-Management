package it.ateam.fcmarket

import android.animation.AnimatorInflater
import android.widget.TextView

/** Stile unico dei pulsanti: blu, grigio solo se disattivato, effetto pressione al tocco. */
fun TextView.styleAsButton() {
    setBackgroundResource(R.drawable.bg_button)
    setTextColor(context.getColorStateList(R.color.button_text))
    stateListAnimator = AnimatorInflater.loadStateListAnimator(context, R.animator.button_press)
}
