#ifndef ACTIONWINDOW_H
#define ACTIONWINDOW_H
#include <QWidget>
class QLineEdit; class QPushButton; class QComboBox; class QTableWidget; class QSpinBox; class QLabel;
class DoubleActionButton;
class ActionWindow : public QWidget {
    Q_OBJECT
public:
    ActionWindow();
private:
    QLabel *status; QLineEdit *entry; QPushButton *toggle; DoubleActionButton *doubleButton;
    QComboBox *choice; QTableWidget *table; QSpinBox *number;
};
#endif
