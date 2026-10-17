package it.ateam.fcmarket

/** Etichette posizioni: sigla IT (codice EN). */
object RoleLabels {
    private val POSITIONS = mapOf(
        "GK" to "PT (GK)", "SW" to "LI (SW)",
        "RWB" to "ED (RWB)", "RB" to "TD (RB)", "RCB" to "DCD (RCB)", "CB" to "DC (CB)", "LCB" to "DCS (LCB)",
        "LB" to "TS (LB)", "LWB" to "ES (LWB)",
        "RDM" to "CDD (RDM)", "CDM" to "CDC (CDM)", "LDM" to "CDS (LDM)",
        "RM" to "ED (RM)", "RCM" to "CCD (RCM)", "CM" to "CC (CM)", "LCM" to "CCS (LCM)", "LM" to "ES (LM)",
        "RAM" to "COD (RAM)", "CAM" to "COC (CAM)", "LAM" to "COS (LAM)",
        "RF" to "AD (RF)", "CF" to "CA (CF)", "LF" to "AS (LF)",
        "RW" to "AD (RW)", "RS" to "PD (RS)", "ST" to "AT (ST)", "LS" to "PS (LS)", "LW" to "AS (LW)",
    )

    private val ROLES = mapOf(
        "GK_GK" to "Portiere (Goalkeeper)", "GK_SK" to "Portiere libero (Sweeper Keeper)",
        "GK_BPK" to "Portiere costruttore (Ball-Playing Keeper)",
        "LB-RB_FB" to "Terzino (Fullback)", "LB-RB_WB" to "Esterno difensivo (Wingback)",
        "LB-RB_FAB" to "Falso terzino (Falseback)", "LB-RB_AWB" to "Esterno offensivo (Attacking Wingback)",
        "LB-RB_IWB" to "Esterno invertito (Inverted Wingback)",
        "CB_D" to "Difensore (Defender)", "CB_S" to "Stopper (Stopper)",
        "CB_BPD" to "Difensore costruttore (Ball-Playing Defender)", "CB_WDB" to "Difensore laterale (Wide Back)",
        "CM_BTB" to "Centrocampista completo (Box-to-Box)", "CM_H" to "Mediano (Holding)",
        "CM_DLP" to "Regista (Deep-Lying Playmaker)", "CM_PL" to "Playmaker (Playmaker)",
        "CM_HW" to "Semi-ala (Half Winger)", "CDM_H" to "Mediano (Holding)",
        "CDM_DLP" to "Regista (Deep-Lying Playmaker)", "CDM_CH" to "Mediano centrale (Centre Half)",
        "CDM_WH" to "Mediano laterale (Wide Half)", "CDM_BC" to "Insertore (Box Crasher)",
        "CAM_PL" to "Playmaker (Playmaker)", "CAM_HW" to "Semi-ala (Half Winger)",
        "CAM_SS" to "Seconda punta (Shadow Striker)", "CAM_C10" to "Numero 10 (Classic 10)",
        "LM-RM_W" to "Ala (Winger)", "LM-RM_WP" to "Playmaker laterale (Wide Playmaker)",
        "LM-RM_WM" to "Centrocampista laterale (Wide Midfielder)",
        "LM-RM_IF" to "Interno d'attacco (Inside Forward)", "LW-RW_W" to "Ala (Winger)",
        "LW-RW_WP" to "Playmaker laterale (Wide Playmaker)",
        "LW-RW_IF" to "Interno d'attacco (Inside Forward)",
        "ST_AF" to "Punta avanzata (Advanced Forward)", "ST_TF" to "Prima punta (Target Forward)",
        "ST_F9" to "Falso nove (False 9)", "ST_PO" to "Riempitore d'area (Poacher)",
    )

    fun position(code: String): String = POSITIONS[code] ?: code

    fun abbr(code: String): String {
        val label = position(code)
        val i = label.indexOf(" (")
        return if (i > 0) label.substring(0, i) else label
    }

    fun role(value: String, name: String = ROLES[value] ?: value.substringAfter('_')): String {
        val pref = value.substringBefore('_').split('-').joinToString("/") { abbr(it) }
        return "$pref $name"
    }
}
